"""Tests of bounce intake and the temporary-bounce retry on a real PostgreSQL (M6-A3, D-096).

Needed because a permanent bounce must invalidate the address and stop waiting emails, a first
temporary bounce must re-queue the same email for the next business day, and a second temporary
bounce must count as permanent. Also covers the inbound bounce rescue (M6-A3 decision 1). Data is
synthetic.
"""

from datetime import UTC, datetime

from factories.mail import make_inbound_message, make_mail_thread, make_outbox_message
from factories.outreach import make_mailbox, make_outreach_message
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.leads.models import PersonEmail
from app.mail.bounce_intake import record_bounce
from app.mail.detection import BounceSignal
from app.mail.inbound import IngestKind, ingest_candidate
from app.mail.models import BounceKind, BounceRecord, InboundMessage, MailThread, OutboxMessage
from app.mail.reply_contracts import InboundCandidate
from app.outreach.models import OutreachMessage, OutreachMessageStatus

SENT_ID = "<sent-1@us.example>"


def _sent_message(db: Session) -> tuple[MailThread, OutreachMessage]:
    """A sent queue row with its thread and mock Outbox copy (Message-ID SENT_ID)."""
    mailbox = make_mailbox(db)
    thread = make_mail_thread(db, mailbox=mailbox)
    sent_at = datetime(2026, 12, 14, 10, 30, tzinfo=UTC)  # a Monday
    message = make_outreach_message(
        db,
        mailbox=mailbox,
        thread_id=thread.id,
        status=OutreachMessageStatus.SENT,
        sent_at=sent_at,
        scheduled_for=sent_at,
        idempotency_key="draft:abc",
    )
    make_outbox_message(db, message=message, internet_message_id=SENT_ID)
    return thread, message


def _bounce_inbound(db: Session, thread: MailThread) -> InboundMessage:
    """A stored bounce notice on the thread (its own unique Message-ID)."""
    return make_inbound_message(db, thread=thread, from_address="mailer-daemon@mx.example")


def _signal(kind: BounceKind) -> BounceSignal:
    """A bounce signal naming the sent email."""
    return BounceSignal(kind=kind, bounced_address=None, original_message_id=SENT_ID)


def test_permanent_bounce_invalidates_address_and_cancels_waiting(db_session: Session) -> None:
    """Permanent: the record is written, the address is invalid, a waiting message is cancelled."""
    thread, message = _sent_message(db_session)
    # A later step of the same sequence, still waiting, addressed to the same address.
    waiting = make_outreach_message(db_session, person_email_id=message.person_email_id)
    bounce = record_bounce(
        db_session, _bounce_inbound(db_session, thread), _signal(BounceKind.PERMANENT)
    )
    assert bounce.kind is BounceKind.PERMANENT and bounce.outreach_message_id == message.id
    email = db_session.get(PersonEmail, message.person_email_id)
    assert email is not None and email.is_invalid is True
    db_session.refresh(waiting)
    assert waiting.status is OutreachMessageStatus.CANCELLED


def test_recording_the_same_inbound_twice_is_a_no_op(db_session: Session) -> None:
    """A repeat for the same stored email returns the first record and adds none."""
    thread, _ = _sent_message(db_session)
    inbound = _bounce_inbound(db_session, thread)
    first = record_bounce(db_session, inbound, _signal(BounceKind.PERMANENT))
    second = record_bounce(db_session, inbound, _signal(BounceKind.PERMANENT))
    assert second.id == first.id
    assert db_session.scalar(select(func.count()).select_from(BounceRecord)) == 1


def test_first_temporary_bounce_requeues_the_same_row(db_session: Session) -> None:
    """Temporary: the same row is planned for the next business day, key rotated, copy removed."""
    thread, message = _sent_message(db_session)
    bounce = record_bounce(
        db_session, _bounce_inbound(db_session, thread), _signal(BounceKind.TEMPORARY)
    )
    db_session.refresh(message)
    assert bounce.kind is BounceKind.TEMPORARY
    assert message.status is OutreachMessageStatus.PLANNED
    assert message.sent_at is None and message.scheduled_for is None
    assert message.planned_for.date() > now().date() or message.planned_for.weekday() < 5
    assert message.idempotency_key == "draft:abc:retry1"
    copies = db_session.scalar(
        select(func.count())
        .select_from(OutboxMessage)
        .where(OutboxMessage.outreach_message_id == message.id)
    )
    assert copies == 0
    email = db_session.get(PersonEmail, message.person_email_id)
    assert email is not None and email.is_invalid is False


def test_second_temporary_bounce_counts_as_permanent(db_session: Session) -> None:
    """A second temporary bounce for the same row is recorded permanent and invalidates."""
    thread, message = _sent_message(db_session)
    record_bounce(db_session, _bounce_inbound(db_session, thread), _signal(BounceKind.TEMPORARY))
    # The retry sends again: put the row back to sent with a fresh copy, as the sender would.
    message.status = OutreachMessageStatus.SENT
    message.sent_at = message.scheduled_for = now()
    make_outbox_message(db_session, message=message, internet_message_id="<sent-2@us.example>")
    second = record_bounce(
        db_session,
        _bounce_inbound(db_session, thread),
        BounceSignal(BounceKind.TEMPORARY, None, "<sent-2@us.example>"),
    )
    assert second.kind is BounceKind.PERMANENT
    email = db_session.get(PersonEmail, message.person_email_id)
    assert email is not None and email.is_invalid is True


def test_bounce_naming_no_known_email_is_recorded_without_effect(db_session: Session) -> None:
    """An unknown original Message-ID gives a record with no queue row and changes no address."""
    thread, message = _sent_message(db_session)
    bounce = record_bounce(
        db_session,
        _bounce_inbound(db_session, thread),
        BounceSignal(BounceKind.PERMANENT, None, "<unknown@elsewhere.example>"),
    )
    assert bounce.outreach_message_id is None and bounce.person_email_id is None
    email = db_session.get(PersonEmail, message.person_email_id)
    assert email is not None and email.is_invalid is False


def _dsn(thread: MailThread, **overrides: object) -> InboundCandidate:
    """A mail-daemon notice with no In-Reply-To of ours that names SENT_ID in its body."""
    fields: dict[str, object] = {
        "mailbox_id": thread.mailbox_id,
        "internet_message_id": "<dsn-1@mx.example>",
        "from_address": "mailer-daemon@mx.example",
        "subject": "Undeliverable: hello",
        "body_text": (
            f"Final-Recipient: rfc822; jane@acme.example\nStatus: 5.1.1\nMessage-ID: {SENT_ID}\n"
        ),
        "received_at": datetime(2026, 12, 14, 11, 0, tzinfo=UTC),
    }
    return InboundCandidate(**{**fields, **overrides})  # type: ignore[arg-type]


def test_bounce_notice_naming_our_email_is_stored_with_its_signal(db_session: Session) -> None:
    """Rescue: a notice with no thread signal but our Message-ID is stored under the thread."""
    thread, _ = _sent_message(db_session)
    result = ingest_candidate(db_session, _dsn(thread))
    assert result.kind is IngestKind.STORED
    assert result.thread is not None and result.thread.id == thread.id
    assert result.bounce is not None and result.bounce.kind is BounceKind.PERMANENT


def test_bounce_notice_naming_an_unknown_email_is_dropped(db_session: Session) -> None:
    """A notice that names no email of ours leaves no row (D-016)."""
    thread, _ = _sent_message(db_session)
    candidate = _dsn(
        thread,
        body_text="Final-Recipient: rfc822; a@b.example\nStatus: 5.1.1\nMessage-ID: <x@y.example>",
    )
    result = ingest_candidate(db_session, candidate)
    assert result.kind is IngestKind.UNMATCHED
    assert db_session.scalar(select(func.count()).select_from(InboundMessage)) == 0


def test_bounce_notice_for_another_mailbox_is_dropped(db_session: Session) -> None:
    """The notice must arrive in the mailbox that sent the email; another mailbox drops it."""
    thread, _ = _sent_message(db_session)
    other = make_mailbox(db_session)
    result = ingest_candidate(db_session, _dsn(thread, mailbox_id=other.id))
    assert result.kind is IngestKind.UNMATCHED
