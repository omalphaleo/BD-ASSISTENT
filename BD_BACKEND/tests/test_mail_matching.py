"""Tests of thread matching for inbound candidates on a real PostgreSQL (M6-A2).

Needed because only replies in an app-sent thread may be kept (D-016): each match signal, their
order and the same-mailbox rule (M6-A2 decisions 1 to 3) must hold. Data is synthetic.
"""

from datetime import UTC, datetime

from factories.mail import make_inbound_message, make_mail_thread
from sqlalchemy.orm import Session

from app.mail.matching import find_thread_for
from app.mail.models import MailThread
from app.mail.reply_contracts import InboundCandidate


def _candidate(thread: MailThread, **overrides: object) -> InboundCandidate:
    """A candidate for the thread's mailbox that carries no matching signal unless overridden."""
    fields: dict[str, object] = {
        "mailbox_id": thread.mailbox_id,
        "internet_message_id": "<reply-1@prospect.example>",
        "from_address": "jane@acme.example",
        "subject": "Re: hello",
        "body_text": "Thanks",
        "received_at": datetime(2026, 12, 14, tzinfo=UTC),
    }
    return InboundCandidate(**{**fields, **overrides})  # type: ignore[arg-type]


def test_no_signal_matches_nothing(db_session: Session) -> None:
    """A candidate with no ids and no token finds no thread."""
    thread = make_mail_thread(db_session)
    assert find_thread_for(db_session, _candidate(thread)) is None


def test_graph_conversation_id_matches(db_session: Session) -> None:
    """The stored Graph conversation id finds its thread."""
    thread = make_mail_thread(db_session, conversation_id="AAQkAGraph==")
    found = find_thread_for(db_session, _candidate(thread, conversation_id="AAQkAGraph=="))
    assert found is not None and found.id == thread.id


def test_mock_conversation_id_is_the_thread_id(db_session: Session) -> None:
    """Mock mode: the thread's own id in conversation_id finds the thread."""
    thread = make_mail_thread(db_session)
    found = find_thread_for(db_session, _candidate(thread, conversation_id=str(thread.id)))
    assert found is not None and found.id == thread.id


def test_in_reply_to_matches_a_sent_id(db_session: Session) -> None:
    """In-Reply-To naming a sent Message-ID finds the thread."""
    thread = make_mail_thread(db_session, internet_message_ids=["<sent-1@us.example>"])
    found = find_thread_for(db_session, _candidate(thread, in_reply_to="<sent-1@us.example>"))
    assert found is not None and found.id == thread.id


def test_references_match_a_sent_id(db_session: Session) -> None:
    """A sent id only inside References still finds the thread."""
    thread = make_mail_thread(db_session, internet_message_ids=["<sent-1@us.example>"])
    candidate = _candidate(
        thread, in_reply_to="<other@x>", references=("<x@y>", "<sent-1@us.example>")
    )
    found = find_thread_for(db_session, candidate)
    assert found is not None and found.id == thread.id


def test_reply_to_an_earlier_inbound_message_matches(db_session: Session) -> None:
    """In-Reply-To naming a stored inbound reply (not a sent id) finds the thread."""
    thread = make_mail_thread(db_session)
    earlier = make_inbound_message(db_session, thread=thread)
    found = find_thread_for(db_session, _candidate(thread, in_reply_to=earlier.internet_message_id))
    assert found is not None and found.id == thread.id


def test_match_token_is_the_last_resort(db_session: Session) -> None:
    """Only the X-Alphaleo-Match value is present: it finds the thread."""
    thread = make_mail_thread(db_session)
    found = find_thread_for(db_session, _candidate(thread, match_token=thread.match_token))
    assert found is not None and found.id == thread.id


def test_unknown_token_and_ids_match_nothing(db_session: Session) -> None:
    """Ids and token that belong to no thread return None."""
    thread = make_mail_thread(db_session)
    candidate = _candidate(
        thread, in_reply_to="<nope@x>", references=("<nope2@x>",), match_token="unknown"
    )
    assert find_thread_for(db_session, candidate) is None


def test_conversation_id_wins_over_other_signals(db_session: Session) -> None:
    """Signals point at two threads: the conversation id (checked first) decides."""
    first = make_mail_thread(db_session, conversation_id="conv-first")
    second = make_mail_thread(
        db_session, mailbox=None, internet_message_ids=["<sent-2@us.example>"]
    )
    candidate = _candidate(first, conversation_id="conv-first", in_reply_to="<sent-2@us.example>")
    found = find_thread_for(db_session, candidate)
    assert found is not None and found.id == first.id and found.id != second.id


def test_thread_of_another_mailbox_never_matches(db_session: Session) -> None:
    """Every signal is right but the candidate arrived in a different mailbox: no match."""
    thread = make_mail_thread(db_session, internet_message_ids=["<sent-1@us.example>"])
    other = make_mail_thread(db_session)
    candidate = _candidate(
        other,
        conversation_id=str(thread.id),
        in_reply_to="<sent-1@us.example>",
        match_token=thread.match_token,
    )
    assert find_thread_for(db_session, candidate) is None
