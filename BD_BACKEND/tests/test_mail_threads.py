"""Tests of mail thread lookup and Message-ID bookkeeping on a real PostgreSQL (M5-A6).

Needed because the three emails of a sequence must share one conversation: step 1 creates the
thread, a repeat finds it, a follow-up without a thread is refused, and sent Message-IDs are kept
once and in order so replies can be matched later (D-016). Data is synthetic.
"""

import pytest
from factories.mail import make_planned_messages
from sqlalchemy.orm import Session

from app.mail.threads import (
    ThreadNotFoundError,
    earlier_message_ids,
    get_or_create_thread,
    record_message_id,
    require_thread,
)


def test_get_or_create_is_idempotent_and_links_the_queue_row(db_session: Session) -> None:
    """Two calls give the same thread, and the queue row points at it."""
    _, mailbox, messages = make_planned_messages(db_session)
    first = get_or_create_thread(db_session, messages[0])
    again = get_or_create_thread(db_session, messages[0])
    assert first.id == again.id
    assert messages[0].thread_id == first.id
    assert first.mailbox_id == mailbox.id
    assert first.conversation_id is None  # Microsoft's id only arrives with Graph (M7)


def test_follow_ups_of_one_sequence_share_the_thread(db_session: Session) -> None:
    """Steps 2 and 3 find the thread step 1 created and get linked to it."""
    _, _, messages = make_planned_messages(db_session)
    thread = get_or_create_thread(db_session, messages[0])
    assert require_thread(db_session, messages[1]).id == thread.id
    assert messages[1].thread_id == thread.id


def test_follow_up_without_a_thread_is_refused(db_session: Session) -> None:
    """Before step 1 is sent there is no thread, so require_thread raises."""
    _, _, messages = make_planned_messages(db_session)
    with pytest.raises(ThreadNotFoundError):
        require_thread(db_session, messages[1])


def test_two_sequences_get_different_threads_and_tokens(db_session: Session) -> None:
    """Another person's sequence gets its own thread with its own match token."""
    _, _, first = make_planned_messages(db_session)
    _, _, second = make_planned_messages(db_session)
    one = get_or_create_thread(db_session, first[0])
    two = get_or_create_thread(db_session, second[0])
    assert one.id != two.id
    assert one.match_token != two.match_token
    assert len(one.match_token) <= 64  # fits the column


def test_message_ids_are_kept_once_and_in_order(db_session: Session) -> None:
    """Recording the same id twice keeps one entry; a new id is appended after it."""
    _, _, messages = make_planned_messages(db_session)
    thread = get_or_create_thread(db_session, messages[0])
    record_message_id(db_session, thread, "<one@x.example>")
    record_message_id(db_session, thread, "<one@x.example>")
    record_message_id(db_session, thread, "<two@x.example>")
    db_session.expire(thread)
    assert earlier_message_ids(thread) == ("<one@x.example>", "<two@x.example>")
