"""Tests of the simulated-reply service on a real PostgreSQL (M6-A1).

Needed because the Simulate reply screen and the whole reply pipeline depend on the candidate
carrying the right threading ids and match token, on a fresh Message-ID per call, and on a hard
refusal when the sender is not the MockSender (M6-A1 decisions 1 and 2). Data is synthetic and
nothing leaves the machine.
"""

import socket
import uuid

import pytest
from factories.mail import make_planned_messages
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.mail.models import InboundMessage, MailThread, OutboxMessage
from app.mail.rendering import message_id_for
from app.mail.senders import deliver_message
from app.mail.simulate import (
    SimulationNotAllowedError,
    SimulationTargetNotFoundError,
    build_simulated_candidate,
    require_mock_sender,
)


def _send_all(db: Session) -> tuple[list[OutboxMessage], MailThread, str]:
    """Send the three steps through the mock sender; return the copies, thread and mailbox."""
    _, mailbox, messages = make_planned_messages(db)
    for message in messages:
        deliver_message(db, message)
    by_row = {c.outreach_message_id: c for c in db.scalars(select(OutboxMessage))}
    return [by_row[m.id] for m in messages], db.scalars(select(MailThread)).one(), mailbox.address


def test_candidate_carries_thread_ids_and_match_token(db_session: Session) -> None:
    """Replying to step 1: sender is the recipient, ids and token match the thread."""
    copies, thread, mailbox_address = _send_all(db_session)
    first = copies[0]
    candidate = build_simulated_candidate(db_session, first.id, "Sure, send details")
    assert candidate.from_address == first.to_address
    assert candidate.body_text == "Sure, send details"
    assert candidate.in_reply_to == first.internet_message_id
    assert candidate.references == (first.internet_message_id,)
    assert candidate.conversation_id == str(thread.id)
    assert candidate.match_token == thread.match_token
    assert candidate.mailbox_id == thread.mailbox_id
    assert candidate.is_simulated is True
    assert candidate.subject == f"Re: {first.subject}"
    assert candidate.internet_message_id.endswith(f"@{mailbox_address.rpartition('@')[2]}>")


def test_references_run_up_to_the_email_replied_to(db_session: Session) -> None:
    """Replying to step 2: References lists steps 1 and 2 only, In-Reply-To is step 2."""
    copies, _, _ = _send_all(db_session)
    candidate = build_simulated_candidate(db_session, copies[1].id, "Hmm")
    assert candidate.in_reply_to == copies[1].internet_message_id
    assert candidate.references == (
        copies[0].internet_message_id,
        copies[1].internet_message_id,
    )
    # A reply to a "Re:" subject keeps one prefix.
    assert candidate.subject == copies[1].subject


def test_subject_override_is_used(db_session: Session) -> None:
    """An explicit subject replaces the default "Re: ..." subject."""
    copies, _, _ = _send_all(db_session)
    candidate = build_simulated_candidate(db_session, copies[0].id, "x", subject="Unsubscribe")
    assert candidate.subject == "Unsubscribe"


def test_each_call_gets_a_fresh_message_id(db_session: Session) -> None:
    """Two simulations of one email have different Message-IDs (decision 2)."""
    copies, _, _ = _send_all(db_session)
    first = build_simulated_candidate(db_session, copies[0].id, "a")
    second = build_simulated_candidate(db_session, copies[0].id, "b")
    assert first.internet_message_id != second.internet_message_id
    assert first.internet_message_id != message_id_for(uuid.uuid4(), "x@y.example")


def test_building_a_candidate_stores_nothing(db_session: Session) -> None:
    """The service only reads: no inbound row is written and the thread is unchanged."""
    copies, thread, _ = _send_all(db_session)
    before = list(thread.internet_message_ids)
    build_simulated_candidate(db_session, copies[0].id, "a")
    assert db_session.scalar(select(func.count()).select_from(InboundMessage)) == 0
    assert list(thread.internet_message_ids) == before


def test_unknown_outbox_email_is_refused(db_session: Session) -> None:
    """An id with no Outbox copy raises SimulationTargetNotFoundError."""
    with pytest.raises(SimulationTargetNotFoundError):
        build_simulated_candidate(db_session, uuid.uuid4(), "a")


def test_email_without_a_thread_is_refused(db_session: Session) -> None:
    """A copy whose queue row has no thread cannot be replied to."""
    copies, _, _ = _send_all(db_session)
    from app.outreach.models import OutreachMessage

    row = db_session.get(OutreachMessage, copies[0].outreach_message_id)
    assert row is not None
    row.thread_id = None
    db_session.flush()
    with pytest.raises(SimulationTargetNotFoundError):
        build_simulated_candidate(db_session, copies[0].id, "a")


def test_non_mock_sender_is_refused(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Under any sender that is not a MockSender both entry points raise and nothing is built."""

    class FakeGraphSender:
        """Stands in for the M7 Graph sender: anything that is not a MockSender."""

    monkeypatch.setattr("app.mail.simulate.get_sender", lambda db, message: FakeGraphSender())
    copies, _, _ = _send_all(db_session)
    from app.outreach.models import OutreachMessage

    row = db_session.get(OutreachMessage, copies[0].outreach_message_id)
    assert row is not None
    with pytest.raises(SimulationNotAllowedError):
        require_mock_sender(db_session, row)
    with pytest.raises(SimulationNotAllowedError):
        build_simulated_candidate(db_session, copies[0].id, "a")


def test_mock_sender_is_accepted_without_network(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the real MockSender the guard passes, and no socket is opened."""

    def no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("network used")

    copies, _, _ = _send_all(db_session)
    monkeypatch.setattr(socket, "socket", no_network)
    assert build_simulated_candidate(db_session, copies[0].id, "a").is_simulated is True
