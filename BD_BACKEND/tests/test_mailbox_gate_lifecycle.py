"""Gate lifecycle tests: reject, disconnect, the status matrix, revoke between steps (M7-B9).

Needed because B1 and B2 test the gate by flipping `connection_status` directly, and A9 proves the
happy path. Nothing yet proved the gate through the real decision services: an Admin rejecting a
pending mailbox that a campaign is already scheduled on, a Rep disconnecting an approved mailbox
a live campaign uses (decision M7-D9: allow, hold queued mail), the whole status table at once for
the scheduler and the send path in both provider modes, and a revoke that lands between two
steps of one sequence. Held mail must stay queued (never cancelled or failed, M7-D8) and resume
after a fresh approval. Reuses the helpers of test_mailbox_gate_send.py (the in-memory Microsoft
stand-in, the started campaign). Data is synthetic.
"""

from datetime import timedelta

import pytest
from factories.core import make_user
from factories.mailbox_connections import (
    has_stored_token,
    make_admin_and_rep,
)
from factories.mailbox_connections import queued_events as _queued_events_fixture
from factories.outreach import freeze_clock_at
from sqlalchemy.orm import Session
from test_graph_sender import FakeGraph
from test_mailbox_gate_send import (
    FIRST,
    SECOND,
    WEDNESDAY_10,
    WORKER,
    Connection,
    Status,
    _allow_recipient,
    _enable_graph,
    _plan_one_lead,
    _scheduled,
)
from test_mailbox_gate_send import _real_clock as _real_clock_fixture
from test_mailbox_gate_send import graph as _graph_fixture

from app.core import clock
from app.core.models import User, UserRole
from app.mail import connections, mailbox_approval, senders
from app.mail.models import MailboxToken
from app.outreach import mailbox_gate, scheduler, sending
from app.outreach.contracts import DeferReason, SendOutcome
from app.outreach.models import Mailbox, OutreachMessage
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import MAILBOX_RECHECK_DELAY, send_message

ALL_STATUSES = list(Connection)

# Re-register the shared fixtures under their own names so pytest finds them in this module
# (the autouse clock reset gives the real clock back after each test that froze it).
graph = _graph_fixture
queued_events = _queued_events_fixture
_real_clock = _real_clock_fixture


def _set_mode(monkeypatch: pytest.MonkeyPatch, fake: FakeGraph, graph_on: bool) -> None:
    """Pick the provider mode everywhere the gate looks: graph (with the stand-in) or mock."""
    _enable_graph(monkeypatch, fake)
    if not graph_on:
        for module in (mailbox_gate, scheduler, sending, senders):
            monkeypatch.setattr(module, "graph_enabled", lambda: False)


def _store_token(db: Session, mailbox: Mailbox) -> None:
    """Give the mailbox a placeholder token row, as a real connection would have."""
    db.add(
        MailboxToken(
            mailbox_id=mailbox.id, encrypted_refresh_token=b"not-a-real-token", scope="Mail.Send"
        )
    )
    db.flush()


def _owner(db: Session, mailbox: Mailbox) -> User:
    """The user who owns the mailbox (the campaign owner in these tests)."""
    owner = db.get(User, mailbox.owner_id)
    assert owner is not None
    return owner


def _held(row: OutreachMessage) -> bool:
    """True when the row was deferred by the gate (kept in the queue, not cancelled or failed)."""
    return row.status is Status.DEFERRED and row.defer_reason == str(
        DeferReason.MAILBOX_NOT_APPROVED
    )


# --- The whole status table, both provider modes -------------------------------------------------


@pytest.mark.parametrize("graph_on", [True, False], ids=["graph", "mock"])
@pytest.mark.parametrize("status", ALL_STATUSES)
def test_send_path_matrix_every_status_in_both_modes(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    status: Connection,
    graph_on: bool,
) -> None:
    """Graph mode sends only for `approved` and holds the rest; mock mode sends for every status."""
    fake = FakeGraph()
    _set_mode(monkeypatch, fake, graph_on)
    rows, _ = _scheduled(db_session, status)
    _allow_recipient(db_session, rows[FIRST])

    run = send_message(db_session, rows[FIRST].id, WORKER)

    if graph_on and status is not Connection.APPROVED:
        assert run.outcome is SendOutcome.DEFERRED and _held(rows[FIRST])
        assert fake.calls == []
    else:
        assert run.outcome is SendOutcome.SENT


@pytest.mark.parametrize("graph_on", [True, False], ids=["graph", "mock"])
@pytest.mark.parametrize("status", ALL_STATUSES)
def test_scheduler_matrix_every_status_in_both_modes(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    status: Connection,
    graph_on: bool,
) -> None:
    """The scheduler picks a due row only when the gate allows its mailbox, in both modes."""
    _set_mode(monkeypatch, FakeGraph(), graph_on)
    first, mailbox = _plan_one_lead(db_session)
    mailbox.connection_status = status
    db_session.flush()

    result = scheduler_tick(db_session)

    allowed = (not graph_on) or status is Connection.APPROVED
    assert result.scheduled == (1 if allowed else 0)
    assert first.status is (Status.SCHEDULED if allowed else Status.PLANNED)


# --- Rejecting a pending mailbox a campaign already points at ------------------------------------


def test_reject_holds_queued_mail_deletes_the_token_and_keeps_the_sequence(
    db_session: Session, graph: FakeGraph, queued_events: list
) -> None:
    """Admin rejects a pending mailbox: queued mail is held, not cancelled; the token is gone."""
    rows, mailbox = _scheduled(db_session, Connection.PENDING_APPROVAL)
    _store_token(db_session, mailbox)
    admin, _ = make_admin_and_rep(db_session)

    mailbox_approval.reject_mailbox(db_session, admin, mailbox.id, "Not our mailbox")
    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert mailbox.connection_status is Connection.REJECTED
    assert not has_stored_token(db_session, mailbox)
    assert run.outcome is SendOutcome.DEFERRED and _held(rows[FIRST])
    assert rows[SECOND].status not in (Status.CANCELLED, Status.FAILED)
    assert graph.calls == []


def test_a_rejected_mailbox_resumes_only_after_reconnect_and_approval(
    db_session: Session, graph: FakeGraph, queued_events: list
) -> None:
    """Reject, reconnect (pending), approve: the held row is scheduled again, nothing is lost."""
    rows, mailbox = _scheduled(db_session, Connection.PENDING_APPROVAL)
    _store_token(db_session, mailbox)
    admin, _ = make_admin_and_rep(db_session)
    mailbox_approval.reject_mailbox(db_session, admin, mailbox.id, "Wrong account")
    send_message(db_session, rows[FIRST].id, WORKER)

    # The rep connects again: a Rep's connection starts pending, so still nothing is sent.
    mailbox_approval.reset_on_reconnect(mailbox, is_admin=False, user_id=mailbox.owner_id)
    db_session.flush()
    freeze_clock_at(WEDNESDAY_10 + MAILBOX_RECHECK_DELAY + timedelta(minutes=1))
    scheduler_tick(db_session)
    assert rows[FIRST].status is Status.DEFERRED

    mailbox_approval.approve_mailbox(db_session, admin, mailbox.id)
    scheduler_tick(db_session)

    assert rows[FIRST].status is Status.SCHEDULED
    assert rows[FIRST].defer_reason is None


# --- A Rep disconnecting an approved mailbox that a live campaign uses (M7-D9) -------------------


def test_disconnect_is_allowed_and_holds_queued_mail(db_session: Session, graph: FakeGraph) -> None:
    """Rep disconnects an approved mailbox: allowed, the token goes, queued mail is held."""
    rows, mailbox = _scheduled(db_session, Connection.APPROVED)
    _store_token(db_session, mailbox)

    connections.disconnect(db_session, _owner(db_session, mailbox), mailbox.id)
    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert mailbox.connection_status is Connection.NOT_CONNECTED
    assert not has_stored_token(db_session, mailbox)
    assert run.outcome is SendOutcome.DEFERRED and _held(rows[FIRST])
    assert rows[SECOND].status not in (Status.CANCELLED, Status.FAILED)
    assert graph.calls == []


def test_a_disconnected_mailbox_needs_a_fresh_approval_for_a_rep(
    db_session: Session, graph: FakeGraph, queued_events: list
) -> None:
    """After disconnect a Rep's reconnect is pending again, so held mail waits for an Admin."""
    rows, mailbox = _scheduled(db_session, Connection.APPROVED)
    connections.disconnect(db_session, _owner(db_session, mailbox), mailbox.id)
    send_message(db_session, rows[FIRST].id, WORKER)

    mailbox_approval.reset_on_reconnect(mailbox, is_admin=False, user_id=mailbox.owner_id)
    db_session.flush()

    assert mailbox.connection_status is Connection.PENDING_APPROVAL
    assert mailbox_gate.is_sendable(mailbox) is False


# --- A revoke that lands between two steps of one sequence ---------------------------------------


def test_revoke_between_steps_holds_the_follow_up_until_re_approval(
    db_session: Session, graph: FakeGraph, queued_events: list
) -> None:
    """Step 1 is sent; the Admin revokes; the follow-up waits until a fresh approval."""
    rows, mailbox = _scheduled(db_session, Connection.APPROVED)
    _store_token(db_session, mailbox)
    _allow_recipient(db_session, rows[FIRST])
    assert send_message(db_session, rows[FIRST].id, WORKER).outcome is SendOutcome.SENT
    admin = make_user(db_session, role=UserRole.ADMIN)

    mailbox_approval.revoke_mailbox(db_session, admin, mailbox.id, "Left the company")
    calls_after_revoke = list(graph.calls)
    rows[SECOND].planned_for = WEDNESDAY_10 + timedelta(days=7)
    db_session.flush()
    freeze_clock_at(WEDNESDAY_10 + timedelta(days=7))
    scheduler_tick(db_session)
    assert rows[SECOND].status is Status.PLANNED
    assert graph.calls == calls_after_revoke

    mailbox_approval.reset_on_reconnect(mailbox, is_admin=False, user_id=mailbox.owner_id)
    mailbox_approval.approve_mailbox(db_session, admin, mailbox.id)
    scheduler_tick(db_session)

    assert rows[SECOND].status is Status.SCHEDULED
    assert clock.now() >= rows[SECOND].planned_for
