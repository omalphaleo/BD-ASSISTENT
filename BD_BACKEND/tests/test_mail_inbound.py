"""Tests of inbound storage on a real PostgreSQL (M6-A2).

Needed because the pipeline must store a matched reply exactly once, keep nothing for unmatched
mail (D-016) and report the unsubscribe exception without storing it (D-080). Data is synthetic.
"""

from datetime import UTC, datetime

from factories.leads import make_person_email
from factories.mail import make_inbound_message, make_mail_thread, make_outbox_message
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.mail.inbound import IngestKind, ingest_candidate
from app.mail.models import InboundMessage, MailThread
from app.mail.reply_contracts import InboundCandidate


def _candidate(thread: MailThread, **overrides: object) -> InboundCandidate:
    """A matching candidate (it carries the thread's token) unless a field is overridden."""
    fields: dict[str, object] = {
        "mailbox_id": thread.mailbox_id,
        "internet_message_id": "<reply-1@prospect.example>",
        "from_address": "  Jane@Acme.Example ",
        "subject": "Re: hello",
        "body_text": "Sure, send details",
        "received_at": datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
        "in_reply_to": "<sent-1@us.example>",
        "match_token": thread.match_token,
        "is_simulated": True,
    }
    return InboundCandidate(**{**fields, **overrides})  # type: ignore[arg-type]


def _count(db: Session) -> int:
    """Number of stored inbound rows."""
    return db.scalar(select(func.count()).select_from(InboundMessage)) or 0


def test_matched_reply_is_stored_with_its_fields(db_session: Session) -> None:
    """A matching reply is stored once, sender lowercased and trimmed, fields kept."""
    thread = make_mail_thread(db_session)
    result = ingest_candidate(db_session, _candidate(thread))
    assert result.kind is IngestKind.STORED
    assert result.thread is not None and result.thread.id == thread.id
    row = result.inbound
    assert row is not None
    assert row.thread_id == thread.id and row.mailbox_id == thread.mailbox_id
    assert row.from_address == "jane@acme.example"
    assert row.body_text == "Sure, send details" and row.subject == "Re: hello"
    assert row.in_reply_to == "<sent-1@us.example>" and row.is_simulated is True
    assert _count(db_session) == 1


def test_second_ingest_is_a_duplicate_no_op(db_session: Session) -> None:
    """Ingesting the same mail twice returns the first row and adds none."""
    thread = make_mail_thread(db_session)
    first = ingest_candidate(db_session, _candidate(thread))
    second = ingest_candidate(db_session, _candidate(thread))
    assert second.kind is IngestKind.DUPLICATE
    assert first.inbound is not None and second.inbound is not None
    assert second.inbound.id == first.inbound.id and second.thread is not None
    assert _count(db_session) == 1


def test_unrelated_mail_leaves_no_row(db_session: Session) -> None:
    """Mail with no matching thread and an ordinary subject is unmatched and not stored."""
    thread = make_mail_thread(db_session)
    result = ingest_candidate(db_session, _candidate(thread, match_token=None, in_reply_to=None))
    assert result.kind is IngestKind.UNMATCHED
    assert result.inbound is None and result.thread is None
    assert _count(db_session) == 0


def test_unsubscribe_exception_from_an_emailed_address(db_session: Session) -> None:
    """New "Unsubscribe" mail from an emailed address is reported and stores nothing."""
    thread = make_mail_thread(db_session)
    make_outbox_message(db_session, to_address="jane@acme.example")
    candidate = _candidate(thread, subject="Unsubscribe", match_token=None, in_reply_to=None)
    result = ingest_candidate(db_session, candidate)
    assert result.kind is IngestKind.UNSUBSCRIBE_EXCEPTION
    assert result.inbound is None and _count(db_session) == 0


def test_unsubscribe_exception_tolerates_case_re_and_spaces(db_session: Session) -> None:
    """ " re:  UNSUBSCRIBE " and a mixed-case sender still qualify."""
    thread = make_mail_thread(db_session)
    make_outbox_message(db_session, to_address="Jane@Acme.example")
    candidate = _candidate(thread, subject=" re:  UNSUBSCRIBE ", match_token=None, in_reply_to=None)
    assert ingest_candidate(db_session, candidate).kind is IngestKind.UNSUBSCRIBE_EXCEPTION


def test_unsubscribe_subject_from_unknown_sender_is_unmatched(db_session: Session) -> None:
    """The subject alone is not enough: no lead holds the sender and it was never emailed."""
    thread = make_mail_thread(db_session)
    candidate = _candidate(thread, subject="Unsubscribe", match_token=None, in_reply_to=None)
    assert ingest_candidate(db_session, candidate).kind is IngestKind.UNMATCHED_UNSUBSCRIBE
    assert _count(db_session) == 0


def test_unsubscribe_from_a_lead_address_never_emailed_qualifies(db_session: Session) -> None:
    """A lead's address counts even with no Outbox copy, whatever the case of the From line."""
    thread = make_mail_thread(db_session)
    address = "jane@acme.example"
    make_person_email(db_session, address=address, normalized_address=address)
    candidate = _candidate(thread, subject="Unsubscribe", match_token=None, in_reply_to=None)
    assert ingest_candidate(db_session, candidate).kind is IngestKind.UNSUBSCRIBE_EXCEPTION


def test_other_subject_from_emailed_sender_is_unmatched(db_session: Session) -> None:
    """An emailed sender with a different subject and no thread is dropped."""
    thread = make_mail_thread(db_session)
    make_outbox_message(db_session, to_address="jane@acme.example")
    candidate = _candidate(
        thread, subject="Please unsubscribe me", match_token=None, in_reply_to=None
    )
    assert ingest_candidate(db_session, candidate).kind is IngestKind.UNMATCHED


def test_matching_thread_wins_over_the_exception(db_session: Session) -> None:
    """An "Unsubscribe" reply inside a thread is stored normally, not the exception."""
    thread = make_mail_thread(db_session)
    make_outbox_message(db_session, to_address="jane@acme.example")
    result = ingest_candidate(db_session, _candidate(thread, subject="Unsubscribe"))
    assert result.kind is IngestKind.STORED and _count(db_session) == 1


def test_oversized_ids_are_dropped_not_truncated(db_session: Session) -> None:
    """Message-ID, In-Reply-To or sender longer than its column: unmatched, nothing stored."""
    thread = make_mail_thread(db_session)
    long_id = "<" + "a" * 260 + ">"
    for override in (
        {"internet_message_id": long_id},
        {"in_reply_to": long_id},
        {"from_address": "a" * 330 + "@x.example"},
    ):
        assert ingest_candidate(db_session, _candidate(thread, **override)).kind is (
            IngestKind.UNMATCHED
        )
    assert _count(db_session) == 0


def test_same_message_id_in_another_mailbox_is_separate(db_session: Session) -> None:
    """The unique key is mailbox plus Message-ID: another mailbox stores its own copy."""
    first = make_mail_thread(db_session)
    other = make_mail_thread(db_session)
    make_inbound_message(db_session, thread=first, internet_message_id="<reply-1@prospect.example>")
    result = ingest_candidate(db_session, _candidate(other))
    assert result.kind is IngestKind.STORED and _count(db_session) == 2
