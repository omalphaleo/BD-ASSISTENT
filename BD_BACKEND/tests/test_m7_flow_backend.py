"""End-to-end backend flow of M7: connect, approve, send, poll a reply, classify, cancel (M7-A9).

Needed because every M7 piece (OAuth connect, approval, the send gate, the Graph sender, the delta
source, triage) is tested alone, but nothing proved that they fit together. These tests chain the
real services and task bodies on a real PostgreSQL with `MAIL_PROVIDER=graph`; only the edges are
faked: Microsoft (the stateful `FakeMicrosoft` behind the real GraphClient and OAuth code), the AI
provider (`FakeProvider`), the job queue (a recorder) and the task sessions (the test transaction).
The main test is the happy path of the milestone; the others show the gate in the flow: a pending
mailbox sends nothing, and a revoke holds the queued row until it is approved again (M7-D8).
Data is synthetic.
"""

import asyncio
import contextlib
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from factories.core import make_setting, make_user, make_user_session
from factories.outreach import freeze_clock_at, make_startable_campaign, start_campaign_at
from graph_fake_server import (  # noqa: F401 - fixtures are used by name
    VALID_CODE,
    WEDNESDAY_10,
    FakeMicrosoft,
    microsoft_fixture,
    real_clock_afterwards_fixture,
    start_running_campaign,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.fake_classifier import fake_classifier
from app.campaigns.models import Campaign, CampaignStatus, EmailDraft
from app.content.models import EmailStructureStep
from app.core.models import User, UserRole
from app.leads.models import PersonEmail
from app.mail import connections, mailbox_approval, tasks, token_store
from app.mail.connection_contracts import MailboxEvent, MailboxEventPayload
from app.mail.mailbox_approval import approve_mailbox, revoke_mailbox
from app.mail.models import ReplyCategory, ReplyClassification
from app.mail.poller import poll_mailbox
from app.mail.reply_contracts import NOTIFY_REPLY_TASK_NAME
from app.mail.source import get_mail_source
from app.notifications import reply_tasks
from app.notifications.models import Notification
from app.outreach.campaign_control import start_campaign
from app.outreach.contracts import DeferReason, SendOutcome
from app.outreach.mailbox_gate import MailboxNotApprovedError
from app.outreach.models import Mailbox, MailboxConnectionStatus, OutreachMessage
from app.outreach.models import OutreachMessageStatus as Status
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import MAILBOX_RECHECK_DELAY, send_message
from app.outreach.settings import TEST_RECIPIENTS_KEY

FIRST = EmailStructureStep.FIRST_EMAIL
WORKER = "flow-worker"
Connection = MailboxConnectionStatus


class RecordingApp:
    """Stands in for the worker app: records the jobs queued by task name (no live queue)."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def configure_task(self, *, name: str, queueing_lock: str) -> "RecordingApp":
        self.names.append(name)
        return self

    async def defer_async(self, **kwargs: str) -> None:
        """Accept the job; nothing runs it, the test calls the task body itself."""


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[MailboxEventPayload]:
    """Record the mailbox alerts the services would queue (no live queue; B4 owns the sending)."""
    queued: list[MailboxEventPayload] = []
    monkeypatch.setattr(connections, "queue_mailbox_event", queued.append)
    monkeypatch.setattr(mailbox_approval, "queue_mailbox_event", queued.append)
    return queued


def make_rep_and_admin(db: Session) -> tuple[User, User]:
    """A rep who owns the campaign and an admin who approves mailboxes."""
    return make_user(db, role=UserRole.REP), make_user(db, role=UserRole.ADMIN)


def plan_campaign(db: Session, rep: User, fake: FakeMicrosoft) -> tuple[Campaign, Mailbox]:
    """An approved campaign whose rep owns a mailbox that is not connected yet.

    The fake Microsoft account is set to that mailbox's address, as when the rep signs in with
    the account they were given (M7-D12: the Microsoft address must equal the mailbox address).
    """
    # The connection time is read by the delta source, so it must be on the same (frozen) clock.
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db, owner=rep)
    mailbox = db.scalars(select(Mailbox).where(Mailbox.owner_id == rep.id)).one()
    fake.mail = mailbox.address
    return campaign, mailbox


def connect(db: Session, rep: User) -> Mailbox:
    """The rep signs in with Microsoft: begin, then the callback with the code and state."""
    session = make_user_session(db, user=rep)
    url = connections.begin_connect(db, rep, session.id)
    state = parse_qs(urlparse(url).query)["state"][0]
    return connections.complete_connect(db, rep, session.id, code=VALID_CODE, state=state)


def allow_recipient(db: Session, campaign: Campaign) -> None:
    """Put the campaign's prospect on the admin's test-recipient list (D-081, until M8)."""
    message = db.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    ).first()
    assert message is not None
    address = db.get(PersonEmail, message.person_email_id)
    assert address is not None
    make_setting(db, key=TEST_RECIPIENTS_KEY, value=[address.address.lower()], version=1)


def queue_rows(db: Session, campaign: Campaign) -> dict[EmailStructureStep, OutreachMessage]:
    """The campaign's queue rows by step."""
    return {
        db.get(EmailDraft, row.draft_id).step: row
        for row in db.scalars(
            select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
        )
    }


def triage(
    db: Session, monkeypatch: pytest.MonkeyPatch, reply_id: uuid.UUID, category: str
) -> None:
    """Run the real triage task body for one stored reply, then the notify job it queued."""
    recorder = RecordingApp()
    for module in (tasks, reply_tasks):
        monkeypatch.setattr(module, "_session_factory", lambda: lambda: contextlib.nullcontext(db))
    monkeypatch.setattr(tasks, "build_triage_provider", lambda settings: fake_classifier(category))
    monkeypatch.setattr(tasks, "app", recorder)
    asyncio.run(tasks.triage_inbound_task.func(inbound_message_id=str(reply_id)))
    if NOTIFY_REPLY_TASK_NAME in recorder.names:
        reply_tasks.notify_reply_task.func(str(reply_id))


def test_connect_approve_send_poll_classify_and_cancel(
    db_session: Session,
    microsoft: FakeMicrosoft,
    events: list[MailboxEventPayload],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The milestone flow: a rep connects, an admin approves, step 1 is sent through Microsoft,
    the prospect's reply is polled, classified as interested and the rest of the sequence stops.
    """
    rep, admin = make_rep_and_admin(db_session)
    campaign, mailbox = plan_campaign(db_session, rep, microsoft)

    # 1. Connect: a Rep's mailbox waits for approval, its refresh token is stored (encrypted).
    connect(db_session, rep)
    assert mailbox.connection_status is Connection.PENDING_APPROVAL
    assert token_store.load_refresh_token(db_session, mailbox.id) == microsoft.refresh_token
    assert [e.event for e in events] == [MailboxEvent.CONNECTED_PENDING]

    # 2. The gate: a campaign cannot start on a mailbox that is not approved yet.
    with pytest.raises(MailboxNotApprovedError):
        start_campaign(db_session, rep, campaign.id)

    # 3. An admin approves; now the campaign starts and step 1 is queued.
    approve_mailbox(db_session, admin, mailbox.id)
    assert mailbox.connection_status is Connection.APPROVED
    assert events[-1].event is MailboxEvent.APPROVED
    start_campaign_at(db_session, campaign, WEDNESDAY_10)
    allow_recipient(db_session, campaign)
    scheduler_tick(db_session)
    rows = queue_rows(db_session, campaign)

    # 4. Send step 1: draft, send and read back through the real client; the row is sent.
    run = send_message(db_session, rows[FIRST].id, WORKER)
    assert (run.claimed, run.outcome) == (True, SendOutcome.SENT)
    assert rows[FIRST].status is Status.SENT
    (sent,) = microsoft.messages_in("sentitems")
    assert sent["from"]["emailAddress"]["address"] == mailbox.address
    assert microsoft.count("create_draft") == 1

    # 5. The prospect answers; the poll stores the reply on the same thread.
    address = db_session.get(PersonEmail, rows[FIRST].person_email_id)
    assert address is not None
    microsoft.deliver_reply(sent, from_address=address.address.lower(), body="Yes, let's talk.")
    result = poll_mailbox(db_session, mailbox, get_mail_source(db_session, mailbox))
    assert result.stored == 1
    (reply_id,) = result.pending_triage

    # 6. Triage classifies it; the follow-ups are cancelled and the owner is alerted.
    triage(db_session, monkeypatch, reply_id, "interested")
    classification = db_session.scalars(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == reply_id)
    ).one()
    assert classification.category is ReplyCategory.INTERESTED
    for step, row in rows.items():
        if step is not FIRST:
            db_session.refresh(row)
            assert row.status is Status.CANCELLED
    alerts = db_session.scalars(
        select(Notification).where(Notification.inbound_message_id == reply_id)
    ).all()
    assert rep.id in {alert.user_id for alert in alerts}
    assert db_session.get(Campaign, campaign.id).status in {
        CampaignStatus.RUNNING,
        CampaignStatus.COMPLETED,
    }


def test_a_pending_mailbox_sends_nothing(db_session: Session, microsoft: FakeMicrosoft) -> None:
    """A mailbox that is not approved defers its queued row and never calls Microsoft."""
    rows, _ = start_running_campaign(db_session, approved=False)

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert (run.claimed, run.outcome) == (True, SendOutcome.DEFERRED)
    assert rows[FIRST].status is Status.DEFERRED
    assert rows[FIRST].defer_reason == str(DeferReason.MAILBOX_NOT_APPROVED)
    assert microsoft.calls == []


def test_a_revoke_holds_the_queued_row_and_a_reconnect_needs_approval_again(
    db_session: Session, microsoft: FakeMicrosoft, events: list[MailboxEventPayload]
) -> None:
    """Revoke: token deleted, row held (M7-D8); reconnect plus re-approval resume it."""
    rep, admin = make_rep_and_admin(db_session)
    campaign, mailbox = plan_campaign(db_session, rep, microsoft)
    connect(db_session, rep)
    approve_mailbox(db_session, admin, mailbox.id)
    start_campaign_at(db_session, campaign, WEDNESDAY_10)
    allow_recipient(db_session, campaign)
    scheduler_tick(db_session)
    first = queue_rows(db_session, campaign)[FIRST]

    # The admin revokes before the row is sent: it is held, not cancelled, and nothing is sent.
    revoke_mailbox(db_session, admin, mailbox.id, "Left the company")
    assert token_store.load_refresh_token(db_session, mailbox.id) is None
    run = send_message(db_session, first.id, WORKER)
    assert run.outcome is SendOutcome.DEFERRED
    assert first.defer_reason == str(DeferReason.MAILBOX_NOT_APPROVED)
    assert microsoft.messages_in("sentitems") == []

    # The rep reconnects: a Rep needs approval again, so the row is still held.
    connect(db_session, rep)
    assert mailbox.connection_status is Connection.PENDING_APPROVAL
    freeze_clock_at(WEDNESDAY_10 + MAILBOX_RECHECK_DELAY + timedelta(minutes=1))
    scheduler_tick(db_session)
    assert first.status is not Status.SCHEDULED

    # Re-approval: the same row is scheduled again and goes out, once.
    approve_mailbox(db_session, admin, mailbox.id)
    scheduler_tick(db_session)
    assert first.status is Status.SCHEDULED
    assert send_message(db_session, first.id, WORKER).outcome is SendOutcome.SENT
    assert len(microsoft.messages_in("sentitems")) == 1
    assert [e.event for e in events] == [
        MailboxEvent.CONNECTED_PENDING,
        MailboxEvent.APPROVED,
        MailboxEvent.REVOKED,
        MailboxEvent.CONNECTED_PENDING,
        MailboxEvent.APPROVED,
    ]
