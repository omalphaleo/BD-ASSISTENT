"""Tests of crash-window recovery for Graph sends on a real PostgreSQL (M7-A5).

Needed to prove the promise of docs/decisions/03: when a worker dies at any point of a Graph
send, recovery plus the normal pipeline end with exactly one email sent, never two and never none.
A worker "dies" by raising `SimulatedCrash` (a BaseException, which `send_message` does not catch)
at one step of `CrashyGraph`, a stateful in-memory stand-in for Microsoft that counts every real
send. The tests cover each kill point (before the draft, after the draft, before the send, after
the send), each verdict of `graph_recovery`, the wait before a re-create (T-513), the skip rules
(T-512), answers dropped when the row changed meanwhile (T-514) and a second worker.
Two workers share one session here because the `db_session` fixture holds a single connection;
the claim and row-lock logic is still exercised by the interleaving. Data is synthetic.
"""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from test_graph_sender import FIRST, SENT_AT, WORKER, FakeGraph, Status, _setup

from app.core import clock
from app.mail import graph_recovery, senders
from app.mail.connection_contracts import GraphAuthError, GraphTransientError
from app.mail.graph_client import GraphMessage
from app.mail.graph_recovery import (
    GRAPH_RECREATE_AFTER,
    RecoveryState,
    RecoveryVerdict,
    lookup_graph_state,
)
from app.mail.models import MailThread
from app.mail.rendering import message_id_for
from app.outreach import recovery, sending
from app.outreach.contracts import SendOutcome
from app.outreach.models import Mailbox, OutreachMessage
from app.outreach.recovery import STUCK_TIMEOUT, RecoveryResult, recover_stuck
from app.outreach.sending import send_message

# Old enough to be stuck, too young to re-create / old enough to re-create.
PAST_TIMEOUT = STUCK_TIMEOUT + timedelta(minutes=5)
PAST_RECREATE = GRAPH_RECREATE_AFTER + timedelta(minutes=5)


class SimulatedCrash(BaseException):
    """A worker dying: not an Exception, so no `except Exception` in the app swallows it."""


class CrashyGraph(FakeGraph):
    """`FakeGraph` that can kill the worker just before or just after one call.

    Set `crash_before` or `crash_after` to a method name ("create_draft" or "send_draft"). A crash
    "after" happens once Microsoft's side has changed, which is exactly the crash window.
    """

    def __init__(self) -> None:
        super().__init__()
        self.crash_before: str | None = None
        self.crash_after: str | None = None

    def _enter(self, name: str) -> None:
        if name == self.crash_before:
            raise SimulatedCrash
        super()._enter(name)

    def create_draft(self, **fields: str) -> GraphMessage:
        """Create the draft, then die if told to (draft exists at Microsoft, id not yet stored)."""
        draft = super().create_draft(**fields)
        if self.crash_after == "create_draft":
            raise SimulatedCrash
        return draft

    def send_draft(self, draft_id: str) -> None:
        """Send the draft, then die if told to (Microsoft accepted it, our commit never happens)."""
        super().send_draft(draft_id)
        if self.crash_after == "send_draft":
            raise SimulatedCrash

    @property
    def sends(self) -> int:
        """How many times Microsoft was told to send a draft."""
        return self.calls.count("send_draft")


@pytest.fixture(autouse=True)
def _real_clock() -> Iterator[None]:
    """Give every test the real clock back afterwards (freeze_clock_at shifts it)."""
    yield
    clock.reset_offset()


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> CrashyGraph:
    """Graph mode on, with `CrashyGraph` instead of the real client (no network)."""
    fake = CrashyGraph()
    monkeypatch.setattr(senders, "graph_enabled", lambda: True)
    monkeypatch.setattr(sending, "graph_enabled", lambda: True)
    monkeypatch.setattr(senders, "client_for_mailbox", lambda _mailbox_id: fake)
    return fake


def _crash_worker(db: Session, message: OutreachMessage, graph: CrashyGraph) -> None:
    """Run a send that dies at the configured point, then drop whatever it left uncommitted."""
    with pytest.raises(SimulatedCrash):
        send_message(db, message.id, WORKER)
    db.rollback()  # a dead worker's open transaction is gone; only committed work remains


def _age_claim(db: Session, message_id: object, age: timedelta) -> None:
    """Make the claim `age` old, as if the worker died that long ago."""
    db.execute(
        update(OutreachMessage)
        .where(OutreachMessage.id == message_id)
        .values(claimed_at=clock.now() - age)
    )
    db.commit()


def _row(db: Session, message_id: object) -> OutreachMessage:
    """The row, freshly read."""
    return db.scalars(
        select(OutreachMessage)
        .where(OutreachMessage.id == message_id)
        .execution_options(populate_existing=True)
    ).one()


def _dispatch_again(db: Session, message_id: object) -> SendOutcome | None:
    """The next scheduler pick-up: a second send_message call on the same row."""
    return send_message(db, message_id, "worker-2").outcome


# --- the four kill points: exactly one email each -------------------------------------------


def test_death_before_the_draft_is_reset_and_sent_once(
    db_session: Session, graph: CrashyGraph
) -> None:
    """Worker dies before any Graph call: nothing exists, recovery resets, one email is sent."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "create_draft"
    _crash_worker(db_session, first, graph)
    _age_claim(db_session, first.id, PAST_TIMEOUT)

    assert recover_stuck(db_session) == RecoveryResult(reset=1)
    graph.crash_before = None

    assert _dispatch_again(db_session, first.id) is SendOutcome.SENT
    assert graph.sends == 1


def test_death_after_the_draft_but_before_its_id_is_stored_sends_once(
    db_session: Session, graph: CrashyGraph
) -> None:
    """Draft exists at Microsoft but its id was never saved: reset, a new draft, one email."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_after = "create_draft"
    _crash_worker(db_session, first, graph)
    _age_claim(db_session, first.id, PAST_TIMEOUT)
    assert _row(db_session, first.id).graph_draft_id is None

    assert recover_stuck(db_session) == RecoveryResult(reset=1)
    graph.crash_after = None

    assert _dispatch_again(db_session, first.id) is SendOutcome.SENT
    assert graph.sends == 1  # the orphan draft was never sent


def test_death_before_the_send_keeps_the_draft_and_sends_that_same_draft(
    db_session: Session, graph: CrashyGraph
) -> None:
    """Draft id saved, worker dies before sending: reset keeps the id; the same draft is sent."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "send_draft"
    _crash_worker(db_session, first, graph)
    _age_claim(db_session, first.id, PAST_TIMEOUT)
    assert _row(db_session, first.id).graph_draft_id == "draft-1"

    assert recover_stuck(db_session) == RecoveryResult(reset=1)
    assert _row(db_session, first.id).graph_draft_id == "draft-1"  # decision T-511
    assert graph.sends == 0  # recovery never sends itself
    graph.crash_before = None

    assert _dispatch_again(db_session, first.id) is SendOutcome.SENT
    assert graph.sends == 1
    assert graph.calls.count("create_draft") == 1


def test_death_after_the_send_is_finished_from_microsofts_answer(
    db_session: Session, graph: CrashyGraph
) -> None:
    """Microsoft accepted the send, then the worker died: recovery finishes the row, no resend."""
    rows, mailbox = _setup(db_session)
    first = rows[FIRST]
    graph.crash_after = "send_draft"
    _crash_worker(db_session, first, graph)
    _age_claim(db_session, first.id, PAST_TIMEOUT)

    assert recover_stuck(db_session) == RecoveryResult(finished=1)
    graph.crash_after = None

    row = _row(db_session, first.id)
    assert (row.status, row.sent_at, row.graph_message_id) == (Status.SENT, SENT_AT, "draft-1")
    thread = db_session.scalars(select(MailThread)).one()
    assert thread.internet_message_ids == [message_id_for(first.id, mailbox.address)]
    assert thread.conversation_id == "conversation-1"
    assert _dispatch_again(db_session, first.id) is None  # not claimable: already sent
    assert graph.sends == 1


def test_a_second_worker_cannot_send_while_the_row_is_stuck_and_recovery_finishes_it_once(
    db_session: Session, graph: CrashyGraph
) -> None:
    """Worker A dies after the send; worker B finds the row claimed; recovery then finishes it."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_after = "send_draft"
    _crash_worker(db_session, first, graph)
    graph.crash_after = None

    assert send_message(db_session, first.id, "worker-b").claimed is False  # A still owns it
    _age_claim(db_session, first.id, PAST_TIMEOUT)
    assert recover_stuck(db_session) == RecoveryResult(finished=1)
    assert recover_stuck(db_session) == RecoveryResult()  # a second run changes nothing
    assert send_message(db_session, first.id, "worker-b").claimed is False
    assert graph.sends == 1


# --- the other verdicts and the wait before a re-create --------------------------------------


def test_a_missing_draft_is_not_recreated_too_soon(db_session: Session, graph: CrashyGraph) -> None:
    """Draft and sent copy both unknown 20 minutes after the claim: skipped, still `sending`."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "send_draft"
    _crash_worker(db_session, first, graph)
    graph.messages.clear()  # Microsoft shows neither the draft nor a sent copy (yet)
    _age_claim(db_session, first.id, PAST_TIMEOUT)

    assert recover_stuck(db_session) == RecoveryResult(skipped=1)

    row = _row(db_session, first.id)
    assert (row.status, row.graph_draft_id) == (Status.SENDING, "draft-1")


def test_a_missing_draft_is_recreated_after_the_wait_and_sent_once(
    db_session: Session, graph: CrashyGraph
) -> None:
    """Still nothing at Microsoft after the wait: the draft id is cleared, a new draft is sent."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "send_draft"
    _crash_worker(db_session, first, graph)
    graph.messages.clear()
    graph.crash_before = None
    _age_claim(db_session, first.id, PAST_RECREATE)

    assert recover_stuck(db_session) == RecoveryResult(reset=1)
    row = _row(db_session, first.id)
    assert (row.status, row.graph_draft_id) == (Status.SCHEDULED, None)

    assert _dispatch_again(db_session, first.id) is SendOutcome.SENT
    assert graph.calls.count("create_draft") == 2  # the old id was never reused
    assert graph.sends == 1


def test_a_sent_copy_found_in_sent_items_finishes_the_row(
    db_session: Session, graph: CrashyGraph
) -> None:
    """The draft id no longer resolves but Sent Items has our Message-ID: finished, not resent."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "send_draft"
    _crash_worker(db_session, first, graph)
    graph.messages.clear()
    graph.sent_items = (
        GraphMessage(
            id="sent-copy-1",
            internet_message_id="<exchange-chose-this@example.com>",
            conversation_id="conversation-9",
            is_draft=False,
            received_at=None,
            sent_at=SENT_AT,
        ),
    )
    _age_claim(db_session, first.id, PAST_TIMEOUT)

    assert recover_stuck(db_session) == RecoveryResult(finished=1)

    row = _row(db_session, first.id)
    assert (row.status, row.graph_message_id, row.sent_at) == (Status.SENT, "sent-copy-1", SENT_AT)
    thread = db_session.scalars(select(MailThread)).one()
    assert thread.internet_message_ids == ["<exchange-chose-this@example.com>"]
    assert graph.sends == 0


@pytest.mark.parametrize(
    "failure", [GraphTransientError(), GraphAuthError()], ids=["transient", "reconnect_needed"]
)
def test_when_microsoft_cannot_be_asked_the_row_is_left_alone(
    db_session: Session, graph: CrashyGraph, failure: Exception
) -> None:
    """Any Graph failure (even a revoked mailbox): never guess; skipped and still `sending`."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "send_draft"
    _crash_worker(db_session, first, graph)
    graph.crash_before = None
    graph.fail["get_message"] = failure
    _age_claim(db_session, first.id, PAST_RECREATE)  # even very old rows are never guessed at

    assert recover_stuck(db_session) == RecoveryResult(skipped=1)
    assert _row(db_session, first.id).status is Status.SENDING

    del graph.fail["get_message"]  # the mailbox is reachable again: the next run decides
    assert recover_stuck(db_session) == RecoveryResult(reset=1)


def test_a_recent_claim_is_not_looked_at(db_session: Session, graph: CrashyGraph) -> None:
    """A claim younger than the timeout is a live worker: no Microsoft call, no change."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "send_draft"
    _crash_worker(db_session, first, graph)
    calls_before = list(graph.calls)

    assert recover_stuck(db_session) == RecoveryResult()
    assert graph.calls == calls_before
    assert _row(db_session, first.id).status is Status.SENDING


# --- the answer is dropped when the row changed during the lookup ----------------------------


def _change_during_lookup(
    monkeypatch: pytest.MonkeyPatch, change: Callable[[Session, OutreachMessage], None]
) -> None:
    """Run `change` right after recovery asked Microsoft and before it locks the row."""
    real = recovery.recovery_verdict

    def verdict_then_change(db: Session, message: OutreachMessage) -> RecoveryVerdict:
        verdict = real(db, message)
        change(db, message)
        db.commit()
        return verdict

    monkeypatch.setattr(recovery, "recovery_verdict", verdict_then_change)


def test_an_answer_is_dropped_when_another_worker_took_the_row_meanwhile(
    db_session: Session, graph: CrashyGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row left `sending` between lookup and lock: nothing is applied or counted."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_after = "send_draft"
    _crash_worker(db_session, first, graph)
    _age_claim(db_session, first.id, PAST_TIMEOUT)

    def release(db: Session, message: OutreachMessage) -> None:
        db.execute(
            update(OutreachMessage)
            .where(OutreachMessage.id == message.id)
            .values(status=Status.SCHEDULED, claimed_by=None, claimed_at=None)
        )

    _change_during_lookup(monkeypatch, release)

    assert recover_stuck(db_session) == RecoveryResult()
    assert _row(db_session, first.id).status is Status.SCHEDULED  # not finished as sent


def test_an_answer_is_dropped_when_the_draft_id_changed_meanwhile(
    db_session: Session, graph: CrashyGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live worker stored another draft id after the lookup: the old answer is not applied."""
    rows, _ = _setup(db_session)
    first = rows[FIRST]
    graph.crash_before = "send_draft"
    _crash_worker(db_session, first, graph)
    _age_claim(db_session, first.id, PAST_TIMEOUT)

    def replace_draft(db: Session, message: OutreachMessage) -> None:
        db.execute(
            update(OutreachMessage)
            .where(OutreachMessage.id == message.id)
            .values(graph_draft_id="draft-other")
        )

    _change_during_lookup(monkeypatch, replace_draft)

    assert recover_stuck(db_session) == RecoveryResult()
    row = _row(db_session, first.id)
    assert (row.status, row.graph_draft_id) == (Status.SENDING, "draft-other")


# --- the lookup on its own -------------------------------------------------------------------


def _stuck_row(db: Session, graph: CrashyGraph) -> OutreachMessage:
    """A first-email row with a stored draft id, as left by a worker that died before sending."""
    rows, _ = _setup(db)
    graph.crash_before = "send_draft"
    _crash_worker(db, rows[FIRST], graph)
    graph.crash_before = None
    return _row(db, rows[FIRST].id)


def test_lookup_reports_each_state(db_session: Session, graph: CrashyGraph) -> None:
    """lookup_graph_state: no id, still a draft, sent, missing and an error each get a verdict."""
    message = _stuck_row(db_session, graph)

    assert lookup_graph_state(db_session, message, graph).state is RecoveryState.DRAFT

    graph.messages["draft-1"] = replace(graph.messages["draft-1"], is_draft=False, sent_at=SENT_AT)
    sent = lookup_graph_state(db_session, message, graph)
    assert (sent.state, sent.graph_message_id, sent.draft_id) == (
        RecoveryState.SENT,
        "draft-1",
        "draft-1",
    )
    assert sent.result is not None and sent.result.sent_at == SENT_AT

    graph.messages.clear()
    message.claimed_at = clock.now() - PAST_TIMEOUT  # nothing found, but too soon to trust
    assert lookup_graph_state(db_session, message, graph).state is RecoveryState.UNKNOWN
    message.claimed_at = clock.now() - PAST_RECREATE
    assert lookup_graph_state(db_session, message, graph).state is RecoveryState.MISSING

    graph.fail["get_message"] = GraphTransientError()
    assert lookup_graph_state(db_session, message, graph).state is RecoveryState.UNKNOWN

    message.graph_draft_id = None
    assert lookup_graph_state(db_session, message, graph).state is RecoveryState.NO_DRAFT


def test_lookup_uses_our_message_id_for_sent_items(
    db_session: Session, graph: CrashyGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Sent Items search is by the repeatable Message-ID of the row on the mailbox domain."""
    message = _stuck_row(db_session, graph)
    graph.messages.clear()
    asked: list[str] = []
    monkeypatch.setattr(graph, "list_sent_items", lambda mid: asked.append(mid) or ())
    mailbox = db_session.get(Mailbox, message.mailbox_id)

    lookup_graph_state(db_session, message, graph)

    assert asked == [message_id_for(message.id, mailbox.address)]


def test_the_recreate_wait_is_longer_than_the_stuck_timeout() -> None:
    """The wait before re-creating must exceed the stuck timeout, or it would never apply."""
    assert GRAPH_RECREATE_AFTER > STUCK_TIMEOUT
    assert graph_recovery.GRAPH_RECREATE_AFTER == GRAPH_RECREATE_AFTER
