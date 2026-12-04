"""Send attempts and the retry schedule: 30 minutes, 4 hours, 20 hours, then failed (M5-A7).

Needed because a technical failure must not lose the email or hammer the sender: D-097 retries a
failed send after 30 minutes, 4 hours and 20 hours (four attempts in all) and only then marks it
`failed`. This module records each attempt in `send_attempts` and moves the queue row to its next
state. It knows nothing about eligibility, notifications or the other steps of the sequence:
sending.py calls it and, when the outcome is FAILED, cancels the later steps and alerts the rep.

A pending retry is stored as `scheduled` with `scheduled_for` and `next_retry_at` set to the retry
time (M5-A7 decision D1): no new defer reason is needed, and the normal dispatch picks the row up
once it is due. Nothing here commits; the caller owns the transaction.
"""

from datetime import datetime, timedelta
from typing import Final

from sqlalchemy.orm import Session

from app.core.clock import now
from app.outreach.contracts import SendOutcome
from app.outreach.models import OutreachMessage, OutreachMessageStatus, SendAttempt

# D-097: the wait after the 1st, 2nd and 3rd failed attempt. Code constants, not settings: the
# plan fixes them (m5.md section 6).
RETRY_DELAYS: Final = (timedelta(minutes=30), timedelta(hours=4), timedelta(hours=20))
# The first try plus one try per retry delay.
MAX_ATTEMPTS: Final = len(RETRY_DELAYS) + 1
# error_class of an email that could not even be built; retrying cannot fix it (M5-A7 decision 6b).
EMAIL_NOT_READY: Final = "email_not_ready"
ERROR_CLASS_LIMIT: Final = 100  # send_attempts.error_class is VARCHAR(100)


def error_class_of(error: BaseException) -> str:
    """Short, data-free class of a failure: the exception's class name, never its message.

    The message may contain a recipient address or email text, which must not be stored.
    """
    return type(error).__name__[:ERROR_CLASS_LIMIT]


def _release_claim(message: OutreachMessage) -> None:
    """Clear the claim fields together (the table requires both or neither)."""
    message.claimed_by = None
    message.claimed_at = None


def _record_attempt(
    db: Session,
    message: OutreachMessage,
    error_class: str | None,
    started_at: datetime,
) -> None:
    """Count the attempt and store its `send_attempts` row (no error class means it worked)."""
    message.attempts += 1
    db.add(
        SendAttempt(
            message_id=message.id,
            attempt_number=message.attempts,
            error_class=error_class,
            started_at=started_at,
            finished_at=now(),
        )
    )


def record_success(db: Session, message: OutreachMessage, started_at: datetime) -> None:
    """Store the successful attempt (the caller sets `sent` and the send time)."""
    _record_attempt(db, message, None, started_at)


def record_failure(
    db: Session, message: OutreachMessage, error_class: str, started_at: datetime
) -> SendOutcome:
    """Store a failed attempt and move the row on: retry later, or `failed` after the last try.

    Returns:
        RETRY_SCHEDULED when another attempt is planned, FAILED when the attempts are used up.
    """
    _record_attempt(db, message, error_class, started_at)
    _release_claim(message)
    if message.attempts >= MAX_ATTEMPTS:
        message.status = OutreachMessageStatus.FAILED
        message.scheduled_for = None
        message.next_retry_at = None
        message.defer_reason = None
        return SendOutcome.FAILED
    retry_at = now() + RETRY_DELAYS[message.attempts - 1]
    message.status = OutreachMessageStatus.SCHEDULED
    message.scheduled_for = retry_at
    message.next_retry_at = retry_at
    message.defer_reason = None
    return SendOutcome.RETRY_SCHEDULED


def fail_immediately(
    db: Session, message: OutreachMessage, error_class: str, started_at: datetime
) -> SendOutcome:
    """Mark the row `failed` without retries (the email cannot be built, M5-A7 decision 6b).

    The attempt is counted, because a `failed` row must have at least one attempt.
    """
    _record_attempt(db, message, error_class, started_at)
    _release_claim(message)
    message.status = OutreachMessageStatus.FAILED
    message.scheduled_for = None
    message.next_retry_at = None
    message.defer_reason = None
    return SendOutcome.FAILED
