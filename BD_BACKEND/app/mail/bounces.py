"""Act on a bounce: invalidate the address, stop the sequence, merge a same-name twin (T-354).

Needed because a permanent bounce (D-096) must stop every waiting email to that address and,
when the person has a same-name, same-company twin (an open name_and_company pair that
eligibility lets us contact), fold the bounced record into the twin so outreach continues
on the address that works. Soft (temporary) bounces retry once and never reach this code.
The caller (the inbound-mail job) owns the commit.
"""

import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.compliance.bounce_suppression import record_bounced_emails
from app.core.models import User
from app.leads.duplicates import resolve_bounced_duplicate
from app.leads.models import MergeRecord, PersonEmail
from app.mail.models import BounceKind, BounceRecord
from app.outreach.models import OutreachMessage, OutreachMessageStatus

# Waiting states only: a SENDING row is held by a worker and a SENT row is history.
_PENDING_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.DEFERRED,
    OutreachMessageStatus.HELD,
)


def cancel_pending_messages(db: Session, person_email_id: uuid.UUID) -> int:
    """Cancel every waiting message addressed to one address (D-082); returns how many."""
    messages = db.scalars(
        select(OutreachMessage)
        .where(
            OutreachMessage.person_email_id == person_email_id,
            OutreachMessage.status.in_(_PENDING_STATUSES),
        )
        .with_for_update()
    ).all()
    for message in messages:
        message.status = OutreachMessageStatus.CANCELLED
        message.scheduled_for = None
        message.next_retry_at = None
        message.defer_reason = None
    return len(messages)


def handle_bounce(
    db: Session, bounce: BounceRecord, *, actor: User | None = None
) -> MergeRecord | None:
    """Apply a recorded bounce; only a permanent one changes anything.

    A permanent bounce flags the address invalid (D-073), records it in the persistent bounce
    list, cancels its waiting messages, then asks leads to merge the person into a same-name
    twin that still has a valid address.

    Returns:
        The MergeRecord when a twin absorbed the bounced person, otherwise None (a temporary
        bounce, an unknown address, or a person with no usable twin).
    """
    if bounce.kind != BounceKind.PERMANENT or bounce.person_email_id is None:
        return None
    email = db.get(PersonEmail, bounce.person_email_id)
    if email is None:
        return None
    email.is_invalid = True
    # Persist the bounce by address so deleting the lead later cannot erase it: a re-import of
    # the same file is then rejected as "previously_bounced" instead of re-creating the lead.
    message = (
        db.get(OutreachMessage, bounce.outreach_message_id)
        if bounce.outreach_message_id is not None
        else None
    )
    record_bounced_emails(
        db,
        [email.normalized_address],
        source_campaign_id=message.campaign_id if message is not None else None,
        bounce_reason="permanent bounce",
    )
    cancel_pending_messages(db, email.id)
    db.flush()
    return resolve_bounced_duplicate(db, email.person_id, email.id, actor=actor)
