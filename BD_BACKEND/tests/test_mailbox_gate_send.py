"""Tests of the Mailbox Approval Gate in the send path and the scheduler (M7-B2).

Needed to prove decision M7-D8: a mailbox that is not `approved` sends nothing, its queued mail is
deferred (reason `mailbox_not_approved`, retried after 15 minutes) instead of cancelled or failed,
the scheduler leaves such rows alone, and mail resumes by itself after re-approval. Mock mode must
be unchanged. Microsoft is replaced by `FakeGraph` from test_graph_sender.py; the two-worker test
uses its own throwaway database because a row lock only shows between real connections. Data is
synthetic.
"""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from conftest import alembic_config
from factories.core import make_setting
from factories.outreach import freeze_clock_at, make_startable_campaign, start_campaign_at
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_graph_sender import FakeGraph

from app.campaigns.models import Campaign, EmailDraft
from app.content.models import EmailStructureStep
from app.core import clock
from app.leads.models import PersonEmail
from app.mail import graph_sender, senders
from app.mail.connection_contracts import GraphPermanentError
from app.outreach import mailbox_gate, scheduler, sending
from app.outreach.contracts import DeferReason, SendOutcome
from app.outreach.models import (
    Mailbox,
    MailboxConnectionStatus,
    OutreachMessage,
    OutreachMessageStatus,
    SendAttempt,
)
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import MAILBOX_RECHECK_DELAY, SendRunResult, send_message
from app.outreach.settings import TEST_RECIPIENTS_KEY

WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)  # 10:00 in Kolkata, inside the window
FIRST, SECOND = EmailStructureStep.FIRST_EMAIL, EmailStructureStep.FOLLOW_UP_1
Status = OutreachMessageStatus
Connection = MailboxConnectionStatus
WORKER = "test-worker"
NOT_SENDABLE = (
    Connection.NOT_CONNECTED,
    Connection.PENDING_APPROVAL,
    Connection.REJECTED,
    Connection.REVOKED,
)


@pytest.fixture(autouse=True)
def _real_clock() -> Iterator[None]:
    """Give every test the real clock back afterwards (freeze_clock_at shifts it)."""
    yield
    clock.reset_offset()


def _enable_graph(monkeypatch: pytest.MonkeyPatch, client: object) -> None:
    """Turn graph mode on everywhere the gate looks, with `client` instead of Microsoft."""
    for module in (mailbox_gate, scheduler, sending, senders):
        monkeypatch.setattr(module, "graph_enabled", lambda: True)
    monkeypatch.setattr(senders, "client_for_mailbox", lambda _mailbox_id: client)


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    """Graph mode on with the in-memory Microsoft stand-in (nothing touches the network)."""
    fake = FakeGraph()
    _enable_graph(monkeypatch, fake)
    return fake


def _owner_mailbox(db: Session, campaign: Campaign) -> Mailbox:
    """The campaign owner's mailbox (the factory makes one; Start stores it on the campaign)."""
    return db.scalars(select(Mailbox).where(Mailbox.owner_id == campaign.owner_id)).one()


def _allow_recipient(db: Session, message: OutreachMessage) -> None:
    """Put the row's recipient on the test-recipient list (D-081), which the Graph sender needs."""
    address = db.get(PersonEmail, message.person_email_id).address
    make_setting(db, key=TEST_RECIPIENTS_KEY, value=[address.lower()], version=1)
    db.flush()


def _scheduled(
    db: Session, status: MailboxConnectionStatus
) -> tuple[dict[EmailStructureStep, OutreachMessage], Mailbox]:
    """A running one-lead campaign with step 1 scheduled while its mailbox is `approved`.

    The mailbox is moved to `status` afterwards, which is the "revoked after scheduling" case.
    """
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db)
    mailbox = _owner_mailbox(db, campaign)
    # Approved before Start: in graph mode Start itself refuses an unapproved mailbox (B1).
    mailbox.connection_status = Connection.APPROVED
    db.flush()
    start_campaign_at(db, campaign, WEDNESDAY_10)
    scheduler_tick(db)
    rows = {
        db.get(EmailDraft, m.draft_id).step: m
        for m in db.scalars(
            select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
        )
    }
    mailbox.connection_status = status
    db.flush()
    return rows, mailbox


@pytest.mark.parametrize("status", NOT_SENDABLE)
def test_a_mailbox_that_is_not_approved_defers_the_row_and_sends_nothing(
    db_session: Session, graph: FakeGraph, status: MailboxConnectionStatus
) -> None:
    """Pending, rejected, revoked or unconnected: deferred with the reason, no Graph call."""
    rows, _ = _scheduled(db_session, status)

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert (run.claimed, run.outcome) == (True, SendOutcome.DEFERRED)
    first = rows[FIRST]
    assert first.status is Status.DEFERRED
    assert first.defer_reason == str(DeferReason.MAILBOX_NOT_APPROVED)
    assert abs(first.next_retry_at - (clock.now() + MAILBOX_RECHECK_DELAY)) < timedelta(seconds=5)
    assert (first.scheduled_for, first.claimed_by, first.claimed_at) == (None, None, None)
    assert graph.calls == []


def test_the_sequence_is_kept_not_cancelled(db_session: Session, graph: FakeGraph) -> None:
    """A revoked mailbox leaves the later steps planned and writes no send attempt."""
    rows, _ = _scheduled(db_session, Connection.REVOKED)

    send_message(db_session, rows[FIRST].id, WORKER)

    assert rows[SECOND].status is Status.PLANNED
    attempts = db_session.scalars(select(SendAttempt)).all()
    assert attempts == []


def test_an_approved_mailbox_still_sends(db_session: Session, graph: FakeGraph) -> None:
    """Approved mailbox in graph mode: the gate lets the row through and it is sent."""
    rows, _ = _scheduled(db_session, Connection.APPROVED)
    _allow_recipient(db_session, rows[FIRST])

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.SENT
    assert rows[FIRST].status is Status.SENT


def test_mock_mode_is_unchanged_for_an_unapproved_mailbox(db_session: Session) -> None:
    """Mock mode: the gate is off, so a not-connected mailbox still sends to the mock Outbox."""
    rows, _ = _scheduled(db_session, Connection.NOT_CONNECTED)

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.SENT


def test_a_late_mailbox_refusal_from_the_sender_defers_instead_of_failing(
    db_session: Session, graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revoked after the recheck: the Graph sender refuses, the row is deferred, not failed."""
    rows, _ = _scheduled(db_session, Connection.APPROVED)
    # The recheck sees `approved`; the sender's own gate then refuses (a revoke in between).
    monkeypatch.setattr("app.mail.graph_sender.is_sendable", lambda _status: False)

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.DEFERRED
    assert rows[FIRST].status is Status.DEFERRED
    assert rows[FIRST].defer_reason == str(DeferReason.MAILBOX_NOT_APPROVED)
    assert rows[SECOND].status is Status.PLANNED  # the sequence was not cancelled


def test_the_deferral_word_matches_the_senders_refusal_word() -> None:
    """`sending` compares against DeferReason; it must equal the word graph_sender raises."""
    assert str(DeferReason.MAILBOX_NOT_APPROVED) == graph_sender.MAILBOX_NOT_APPROVED


def test_another_permanent_graph_error_still_fails_fast(
    db_session: Session, graph: FakeGraph
) -> None:
    """Regression (A4): a non-retryable error other than the gate fails the row at once."""
    rows, _ = _scheduled(db_session, Connection.APPROVED)
    graph.fail["create_draft"] = GraphPermanentError("bad_recipient")
    _allow_recipient(db_session, rows[FIRST])

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.FAILED
    assert rows[FIRST].status is Status.FAILED


def _plan_one_lead(db: Session) -> tuple[OutreachMessage, Mailbox]:
    """A started one-lead campaign whose first email is planned and due, mailbox not yet set."""
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db)
    _owner_mailbox(db, campaign).connection_status = Connection.APPROVED  # B1: Start gate
    db.flush()
    start_campaign_at(db, campaign, WEDNESDAY_10)
    first = db.scalars(
        select(OutreachMessage)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .where(OutreachMessage.campaign_id == campaign.id, EmailDraft.step == FIRST)
    ).one()
    return first, db.get(Mailbox, first.mailbox_id)


@pytest.mark.parametrize("status", NOT_SENDABLE)
def test_the_scheduler_leaves_rows_of_a_mailbox_that_is_not_approved_untouched(
    db_session: Session, graph: FakeGraph, status: MailboxConnectionStatus
) -> None:
    """Graph mode: a due planned row of a non-approved mailbox is not scheduled or written."""
    first, mailbox = _plan_one_lead(db_session)
    mailbox.connection_status = status
    db_session.flush()

    result = scheduler_tick(db_session)

    assert result.scheduled == 0
    assert first.status is Status.PLANNED
    assert first.defer_reason is None


def test_the_scheduler_resumes_the_row_after_the_mailbox_is_approved(
    db_session: Session, graph: FakeGraph
) -> None:
    """Re-approval: the same row is scheduled by the next tick, no pause or resume needed."""
    first, mailbox = _plan_one_lead(db_session)
    mailbox.connection_status = Connection.REVOKED
    db_session.flush()
    scheduler_tick(db_session)
    mailbox.connection_status = Connection.APPROVED
    db_session.flush()

    scheduler_tick(db_session)

    assert first.status is Status.SCHEDULED


def test_a_deferred_row_is_scheduled_again_once_approved(
    db_session: Session, graph: FakeGraph
) -> None:
    """A row deferred by the send-time recheck comes back after its retry time and approval."""
    rows, mailbox = _scheduled(db_session, Connection.REVOKED)
    send_message(db_session, rows[FIRST].id, WORKER)
    mailbox.connection_status = Connection.APPROVED
    db_session.flush()
    freeze_clock_at(WEDNESDAY_10 + MAILBOX_RECHECK_DELAY + timedelta(minutes=1))

    scheduler_tick(db_session)

    assert rows[FIRST].status is Status.SCHEDULED
    assert rows[FIRST].defer_reason is None


def test_the_scheduler_ignores_the_gate_in_mock_mode(db_session: Session) -> None:
    """Mock mode: a not-connected mailbox's due row is scheduled as before."""
    first, mailbox = _plan_one_lead(db_session)
    mailbox.connection_status = Connection.NOT_CONNECTED
    db_session.flush()

    scheduler_tick(db_session)

    assert first.status is Status.SCHEDULED


@pytest.fixture(scope="module")
def isolated_engine(test_database_url: str) -> Iterator[Engine]:
    """A separate migrated database for the two-worker test, dropped when the module ends."""
    base = make_url(test_database_url)
    name = f"{base.database}_gate_send"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = base.set(database=name).render_as_string(hide_password=False)
    command.upgrade(alembic_config(url), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def test_two_workers_send_nothing_after_the_revoke_is_committed(
    isolated_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revoke committed, then two workers race: nobody sends and Microsoft is never called."""

    class ForbiddenGraph:
        """Any call means an email could have gone out; the test must never reach it."""

        def __getattr__(self, name: str) -> object:
            raise AssertionError(f"Graph was called: {name}")

    _enable_graph(monkeypatch, ForbiddenGraph())
    freeze_clock_at(WEDNESDAY_10)
    with Session(isolated_engine) as setup:
        campaign = make_startable_campaign(setup)
        _owner_mailbox(setup, campaign).connection_status = Connection.APPROVED
        setup.commit()
        start_campaign_at(setup, campaign, WEDNESDAY_10)
        scheduler_tick(setup)
        row_id = setup.scalars(
            select(OutreachMessage.id)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(OutreachMessage.campaign_id == campaign.id, EmailDraft.step == FIRST)
        ).one()
        # The admin's revoke, committed after the row was scheduled.
        _owner_mailbox(setup, campaign).connection_status = Connection.REVOKED
        setup.commit()
    barrier = threading.Barrier(2)
    results: list[SendRunResult] = []
    errors: list[BaseException] = []

    def worker(label: str) -> None:
        try:
            with Session(isolated_engine, expire_on_commit=False) as session:
                barrier.wait()
                results.append(send_message(session, row_id, label))
        except BaseException as error:  # noqa: BLE001 - surfaced to the test thread below
            errors.append(error)

    threads = [threading.Thread(target=worker, args=(f"worker-{n}",)) for n in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert [run.outcome for run in results if run.claimed] == [SendOutcome.DEFERRED]
    with Session(isolated_engine) as check:
        row = check.get(OutreachMessage, row_id)
        assert row.status is Status.DEFERRED
        assert row.sent_at is None
