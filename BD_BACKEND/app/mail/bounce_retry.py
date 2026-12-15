"""Retry an email once after a temporary bounce (M6-A3, D-096).

Needed because a full mailbox or a deferred delivery is not the prospect's fault: the same email
goes out again on the next business day, and a second temporary bounce is treated as permanent
(decided in bounce_intake.record_bounce). The queue row is reset in place so the scheduler and
the sender pick it up as usual. Never commits; the caller owns the transaction.
"""

import uuid
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.models import BounceKind, BounceRecord, OutboxMessage
from app.outreach.calendar import add_business_days
from app.outreach.models import OutreachMessage, OutreachMessageStatus

RETRY_KEY_SUFFIX: Final = ":retry1"


def has_earlier_temporary_bounce(db: Session, outreach_message_id: uuid.UUID) -> bool:
    """True when this queue row already bounced temporarily once (so the retry was used up)."""
    return (
        db.scalars(
            select(BounceRecord.id)
            .where(
                BounceRecord.outreach_message_id == outreach_message_id,
                BounceRecord.kind == BounceKind.TEMPORARY,
            )
            .limit(1)
        ).first()
        is not None
    )


def schedule_temporary_retry(db: Session, bounce: BounceRecord) -> bool:
    """Put the bounced email back in the queue for the next business day, at the same step.

    The same row is reset to `planned`: the send slot, claim and `sent_at` are cleared, and the
    idempotency key gets a retry suffix so the new send is not mistaken for the first. The stale
    mock Outbox copy is removed, because the mock sender returns a stored copy instead of
    sending again. The time of day of the first send is kept (it was inside the sending window);
    the scheduler still applies caps and the window.

    Returns:
        True when the row was re-queued; False when the bounce names no queue row or the row is
        not a sent email.
    """
    if bounce.outreach_message_id is None:
        return False
    message = db.get(OutreachMessage, bounce.outreach_message_id, with_for_update=True)
    if message is None or message.status is not OutreachMessageStatus.SENT:
        return False
    sent_at = message.sent_at or now()
    next_day = add_business_days(now().date(), 1)
    message.planned_for = datetime.combine(next_day, sent_at.astimezone(UTC).timetz())
    message.status = OutreachMessageStatus.PLANNED
    message.scheduled_for = None
    message.sent_at = None
    message.defer_reason = None
    message.next_retry_at = None
    message.claimed_by = None
    message.claimed_at = None
    if not message.idempotency_key.endswith(RETRY_KEY_SUFFIX):
        message.idempotency_key = f"{message.idempotency_key}{RETRY_KEY_SUFFIX}"
    db.execute(delete(OutboxMessage).where(OutboxMessage.outreach_message_id == message.id))
    db.flush()
    return True
