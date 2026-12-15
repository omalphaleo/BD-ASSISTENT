"""Match a bounce notice to the email that bounced and act on it (M6-A3).

Needed because a bounce must reach the queue row it belongs to (D-096): a permanent one
invalidates the address and stops the sequence through the existing handle_bounce, a temporary
one is retried once (bounce_retry.py). Detection is rules only (mail/detection.py), so no AI is
involved. Never commits; the caller (the inbound-mail job) owns the transaction.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.mail.bounce_retry import has_earlier_temporary_bounce, schedule_temporary_retry
from app.mail.bounces import handle_bounce
from app.mail.detection import BounceSignal
from app.mail.models import BounceKind, BounceRecord, InboundMessage, OutboxMessage
from app.outreach.models import OutreachMessage

AUDIT_OBJECT_TYPE = "bounce_record"


def find_bounced_message(db: Session, message_ids: Iterable[str | None]) -> OutreachMessage | None:
    """The queue row whose sent Message-ID is the first of `message_ids` that we sent.

    A bounce names the original email in its body or in In-Reply-To / References; ids that are
    not ours (the mail daemon's own) simply find nothing.
    """
    for message_id in message_ids:
        if not message_id:
            continue
        message = db.scalars(
            select(OutreachMessage)
            .join(OutboxMessage, OutboxMessage.outreach_message_id == OutreachMessage.id)
            .where(OutboxMessage.internet_message_id == message_id)
        ).first()
        if message is not None:
            return message
    return None


def _existing_record(db: Session, inbound_id: uuid.UUID) -> BounceRecord | None:
    """The bounce already recorded for this inbound email, if any."""
    return db.scalars(
        select(BounceRecord).where(BounceRecord.inbound_message_id == inbound_id)
    ).one_or_none()


def record_bounce(db: Session, inbound: InboundMessage, signal: BounceSignal) -> BounceRecord:
    """Write the BounceRecord for a stored bounce notice and apply its effect (D-096).

    A second temporary bounce for the same queue row is recorded as permanent, so the address
    becomes invalid. A permanent bounce calls `handle_bounce` (invalid address, waiting messages
    cancelled, twin merge); a temporary one asks `schedule_temporary_retry`. Recording twice for
    the same email changes nothing. The audit event holds ids and kinds only.
    """
    existing = _existing_record(db, inbound.id)
    if existing is not None:
        return existing
    message = find_bounced_message(db, (signal.original_message_id, inbound.in_reply_to))
    kind = signal.kind
    if (
        kind is BounceKind.TEMPORARY
        and message is not None
        and has_earlier_temporary_bounce(db, message.id)
    ):
        kind = BounceKind.PERMANENT
    bounce = BounceRecord(
        inbound_message_id=inbound.id,
        outreach_message_id=message.id if message is not None else None,
        person_email_id=message.person_email_id if message is not None else None,
        kind=kind,
    )
    try:
        # Savepoint: a concurrent identical insert rolls back alone and the winner is returned.
        with db.begin_nested():
            db.add(bounce)
            db.flush()
    except IntegrityError:
        existing = _existing_record(db, inbound.id)
        if existing is None:
            raise
        return existing
    if kind is BounceKind.PERMANENT:
        handle_bounce(db, bounce)
        record(
            db,
            action=AuditAction.REPLY_SEQUENCE_STOPPED,
            object_type=AUDIT_OBJECT_TYPE,
            object_id=str(bounce.id),
            summary={
                "source": "bounce",
                "kind": kind.value,
                "message_matched": message is not None,
            },
        )
    else:
        schedule_temporary_retry(db, bounce)
    return bounce
