"""Store a matched inbound reply once and drop everything else (M6-A2).

Needed because the reply pipeline must keep only real replies to app-sent threads (D-016,
plan rule 13) and must survive a second poll of the same mail. `ingest_candidate` is the first
pipeline step after a MailSource: triage (M6-A5) works on what it stores, and the unsubscribe
exception (D-080) is reported here and acted on by M6-A3. A bounce notice that names an email
we sent is stored under that email's thread even when ordinary matching would miss it (M6-A3
decision 1), so its BounceRecord has a row to point at. It never commits; the caller owns the
transaction.
"""

import enum
from dataclasses import dataclass
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.leads.models import PersonEmail
from app.mail.bounce_intake import find_bounced_message
from app.mail.detection import BounceSignal, detect_bounce
from app.mail.matching import find_thread_for
from app.mail.models import InboundMessage, MailThread, OutboxMessage
from app.mail.rendering import UNSUBSCRIBE_SUBJECT
from app.mail.reply_contracts import InboundCandidate

# Column widths of inbound_messages; a longer value cannot be stored (and a cut id would break
# idempotency), so such mail is dropped as unmatched (M6-A2 decision 5).
_MAX_MESSAGE_ID_LENGTH: Final = 255
_MAX_ADDRESS_LENGTH: Final = 320
_REPLY_PREFIX: Final = "re:"


class IngestKind(enum.StrEnum):
    """What `ingest_candidate` did with a candidate."""

    STORED = "stored"
    DUPLICATE = "duplicate"  # already stored by an earlier poll: nothing changed
    UNMATCHED = "unmatched"  # no app-sent thread (or unusable ids): nothing stored (D-016)
    UNSUBSCRIBE_EXCEPTION = "unsubscribe_exception"  # D-080: not stored here, the poller acts
    # "Unsubscribe" from a sender matching nobody: nothing stored, a person is alerted.
    UNMATCHED_UNSUBSCRIBE = "unmatched_unsubscribe"


@dataclass(frozen=True)
class IngestResult:
    """Outcome of one ingest. `inbound` and `thread` are set for stored and duplicate only.

    `bounce` is set when the stored mail is a bounce notice for an email we sent; the caller
    passes it to `bounce_intake.record_bounce`.
    """

    kind: IngestKind
    inbound: InboundMessage | None = None
    thread: MailThread | None = None
    bounce: BounceSignal | None = None


def _is_unsubscribe_subject(subject: str) -> bool:
    """True for "Unsubscribe" ignoring case and spaces, with one optional leading "Re:"."""
    text = subject.strip().casefold()
    if text.startswith(_REPLY_PREFIX):
        text = text[len(_REPLY_PREFIX) :].strip()
    return text == UNSUBSCRIBE_SUBJECT.casefold()


def _app_has_emailed(db: Session, address: str) -> bool:
    """True when some Outbox copy was addressed to this (lowercase) address, any mailbox."""
    return (
        db.scalars(
            select(OutboxMessage.id).where(func.lower(OutboxMessage.to_address) == address).limit(1)
        ).first()
        is not None
    )


def _is_lead_address(db: Session, address: str) -> bool:
    """True when some lead holds this (lowercase) address, whether or not it was emailed."""
    return (
        db.scalars(
            select(PersonEmail.id).where(PersonEmail.normalized_address == address).limit(1)
        ).first()
        is not None
    )


def _existing(db: Session, candidate: InboundCandidate) -> InboundMessage | None:
    """The stored row for this mailbox and Message-ID, if a previous poll saved it."""
    return db.scalars(
        select(InboundMessage).where(
            InboundMessage.mailbox_id == candidate.mailbox_id,
            InboundMessage.internet_message_id == candidate.internet_message_id,
        )
    ).one_or_none()


def _bounce_thread(
    db: Session, candidate: InboundCandidate
) -> tuple[MailThread, BounceSignal] | None:
    """The thread of the email a bounce notice reports, with the bounce, or None.

    Runs before ordinary matching because a mail-daemon notice often carries no In-Reply-To of
    ours; it is kept only when its body or headers name an email we sent (D-016 still holds).
    """
    signal = detect_bounce(candidate)
    if signal is None:
        return None
    message = find_bounced_message(
        db, (signal.original_message_id, candidate.in_reply_to, *candidate.references)
    )
    if message is None or message.thread_id is None:
        return None
    thread = db.get(MailThread, message.thread_id)
    if thread is None or thread.mailbox_id != candidate.mailbox_id:
        return None
    return thread, signal


def store_reply(
    db: Session, thread: MailThread, candidate: InboundCandidate, sender: str
) -> IngestResult:
    """Insert the reply under a savepoint so a concurrent identical insert is a duplicate."""
    row = InboundMessage(
        thread_id=thread.id,
        mailbox_id=candidate.mailbox_id,
        internet_message_id=candidate.internet_message_id,
        in_reply_to=candidate.in_reply_to,
        received_at=candidate.received_at,
        from_address=sender,
        subject=candidate.subject,
        body_text=candidate.body_text,
        is_simulated=candidate.is_simulated,
    )
    try:
        # Only this insert rolls back if another worker stored the same mail first.
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = _existing(db, candidate)
        if existing is None:
            raise
        return IngestResult(IngestKind.DUPLICATE, existing, thread)
    return IngestResult(IngestKind.STORED, row, thread)


def ingest_candidate(db: Session, candidate: InboundCandidate) -> IngestResult:
    """Match a candidate to its thread and store it once; drop everything unmatched.

    Order: unusable ids are dropped; a repeat of a stored message is a duplicate; a bounce notice
    naming an email we sent is stored under that email's thread; a thread match stores the row;
    with no thread, the D-080 exception applies when the subject is "Unsubscribe" and the sender
    is a lead's address or one the app has emailed. The body is never read to decide who is
    opted out; from any other sender that subject is reported as `unmatched_unsubscribe`.
    Unmatched mail leaves no row, so no subject or body is kept. Never commits.
    """
    sender = candidate.from_address.strip().lower()
    if (
        not candidate.internet_message_id
        or len(candidate.internet_message_id) > _MAX_MESSAGE_ID_LENGTH
        or not sender
        or len(sender) > _MAX_ADDRESS_LENGTH
        or (
            candidate.in_reply_to is not None
            and len(candidate.in_reply_to) > _MAX_MESSAGE_ID_LENGTH
        )
    ):
        return IngestResult(IngestKind.UNMATCHED)
    existing = _existing(db, candidate)
    if existing is not None:
        thread = db.get(MailThread, existing.thread_id)
        return IngestResult(IngestKind.DUPLICATE, existing, thread)
    bounced = _bounce_thread(db, candidate)
    if bounced is not None:
        stored = store_reply(db, bounced[0], candidate, sender)
        return IngestResult(stored.kind, stored.inbound, stored.thread, bounce=bounced[1])
    thread = find_thread_for(db, candidate)
    if thread is not None:
        return store_reply(db, thread, candidate, sender)
    if not _is_unsubscribe_subject(candidate.subject):
        return IngestResult(IngestKind.UNMATCHED)
    if _is_lead_address(db, sender) or _app_has_emailed(db, sender):
        return IngestResult(IngestKind.UNSUBSCRIBE_EXCEPTION)
    return IngestResult(IngestKind.UNMATCHED_UNSUBSCRIBE)
