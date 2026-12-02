"""Tests of the MockSender and the delivery helpers on a real PostgreSQL (M5-A6).

Needed because the Outbox copy is the only record of a mock send: it must hold the exact email,
stay in one thread across the three steps, be written once however often a send is repeated (a
crashed and restarted worker, two workers), take its time from the clock and touch no network
(M5-A6 decisions 1 to 4; m5.md acceptance items). Data is synthetic.
"""

import socket
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from factories.mail import make_outbox_message, make_planned_messages
from factories.outreach import freeze_clock_at
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import EmailDraft
from app.core.clock import reset_offset
from app.mail.mock import MockSender
from app.mail.models import MailThread, OutboxMessage
from app.mail.rendering import MATCH_HEADER, message_id_for
from app.mail.senders import EmailNotReadyError, deliver_message, prepare_email


def _copies(db: Session) -> int:
    """How many Outbox copies exist."""
    return db.scalar(select(func.count()).select_from(OutboxMessage)) or 0


def test_step_one_is_stored_with_both_bodies_and_the_match_header(db_session: Session) -> None:
    """The first email is stored with subject, HTML, text, From, Message-ID and match token."""
    _, mailbox, messages = make_planned_messages(db_session)
    result = deliver_message(db_session, messages[0])
    copy = db_session.scalars(select(OutboxMessage)).one()
    thread = db_session.scalars(select(MailThread)).one()
    assert copy.outreach_message_id == messages[0].id
    assert copy.subject == "A subject"
    assert "Unsubscribe" in copy.body_html
    assert copy.body_text.startswith("Hi Ada")
    assert copy.headers["From"] == mailbox.address
    assert copy.headers[MATCH_HEADER] == thread.match_token
    assert "In-Reply-To" not in copy.headers
    assert "List-Unsubscribe" not in copy.headers  # decision 4: Graph cannot set it
    assert result.message_id == message_id_for(messages[0].id, mailbox.address)
    assert result.conversation_id == str(thread.id)
    assert thread.internet_message_ids == [result.message_id]


def test_sent_time_comes_from_the_clock(db_session: Session) -> None:
    """The result's sent_at is the clock's time, so the test clock moves it."""
    _, _, messages = make_planned_messages(db_session)
    freeze_clock_at(datetime(2030, 1, 2, 10, 0, tzinfo=UTC))
    try:
        result = deliver_message(db_session, messages[0])
    finally:
        reset_offset()
    assert abs((result.sent_at - datetime(2030, 1, 2, 10, 0, tzinfo=UTC)).total_seconds()) < 60


def test_the_three_steps_stay_in_one_thread_with_threading_headers(db_session: Session) -> None:
    """Steps 2 and 3 reply to the previous email, reference all earlier ones and read "Re:"."""
    _, mailbox, messages = make_planned_messages(db_session)
    ids = [message_id_for(m.id, mailbox.address) for m in messages]
    for message in messages:
        deliver_message(db_session, message)
    copies = {c.outreach_message_id: c for c in db_session.scalars(select(OutboxMessage))}
    second, third = copies[messages[1].id], copies[messages[2].id]
    assert second.subject == third.subject == "Re: A subject"
    assert second.headers["In-Reply-To"] == ids[0]
    assert second.headers["References"] == ids[0]
    assert third.headers["In-Reply-To"] == ids[1]
    assert third.headers["References"] == f"{ids[0]} {ids[1]}"
    assert len({m.thread_id for m in messages}) == 1
    thread = db_session.scalars(select(MailThread)).one()
    assert thread.internet_message_ids == ids
    assert copies[messages[0].id].headers[MATCH_HEADER] == third.headers[MATCH_HEADER]


def test_repeating_a_send_creates_no_second_copy(db_session: Session) -> None:
    """A worker killed after the send and restarted gets the same result and one copy."""
    _, _, messages = make_planned_messages(db_session)
    first = deliver_message(db_session, messages[0])
    again = deliver_message(db_session, messages[0])
    assert again == first
    assert _copies(db_session) == 1


def test_a_concurrent_insert_returns_the_other_workers_copy(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If another worker stored the row between the check and the insert, its copy is returned."""
    _, mailbox, messages = make_planned_messages(db_session)
    other = make_outbox_message(
        db_session,
        message=messages[0],
        internet_message_id=message_id_for(messages[0].id, mailbox.address),
    )
    real_lookup = MockSender._existing_copy
    calls = {"count": 0}

    def blind_first_lookup(self: MockSender) -> OutboxMessage | None:
        """Pretend the first lookup ran before the other worker committed."""
        calls["count"] += 1
        return None if calls["count"] == 1 else real_lookup(self)

    monkeypatch.setattr(MockSender, "_existing_copy", blind_first_lookup)
    result = deliver_message(db_session, messages[0])
    assert result.message_id == other.internet_message_id
    assert _copies(db_session) == 1  # the session is still usable after the rolled-back insert


def test_a_follow_up_before_step_one_is_not_ready(db_session: Session) -> None:
    """Step 2 cannot be built before step 1 was sent: there is no thread to reply in."""
    _, _, messages = make_planned_messages(db_session)
    with pytest.raises(EmailNotReadyError):
        prepare_email(db_session, messages[1])
    assert _copies(db_session) == 0


def test_an_empty_draft_is_not_ready(db_session: Session) -> None:
    """A draft without text cannot be sent."""
    _, _, messages = make_planned_messages(db_session)
    draft = db_session.get(EmailDraft, messages[0].draft_id)
    draft.body = "  "
    db_session.flush()
    with pytest.raises(EmailNotReadyError):
        prepare_email(db_session, messages[0])


def test_send_and_reply_reject_the_wrong_kind_of_email(db_session: Session) -> None:
    """A first email may not carry In-Reply-To and a follow-up must carry it."""
    _, _, messages = make_planned_messages(db_session)
    first = prepare_email(db_session, messages[0])
    sender = MockSender(db_session, messages[0])
    with pytest.raises(ValueError, match="must carry In-Reply-To"):
        sender.reply_in_thread(first)
    follow_up = replace(first, in_reply_to="<x@y.example>")
    with pytest.raises(ValueError, match="cannot carry In-Reply-To"):
        sender.send(follow_up)
    assert _copies(db_session) == 0


def test_delivery_opens_no_network_connection(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sending all three steps never creates a socket: nothing leaves the machine."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("network access attempted")

    _, _, messages = make_planned_messages(db_session)
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    for message in messages:
        deliver_message(db_session, message)
    assert _copies(db_session) == 3
