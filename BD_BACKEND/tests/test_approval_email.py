"""Tests for notifications/approval_email.py and its job: admin email on a rep's approval request.

Needed to prove that a rep's request emails every other active admin from the rep's own approved
mailbox with the right subject and a direct link built from FRONTEND_ORIGIN, that user text is
HTML-escaped, that a missing mailbox, a revoked token or a queue failure never fails the request
(the notice and a log line say why), and that a retried job never emails an admin twice.
Microsoft and the job queue are replaced by in-memory fakes; data is synthetic.
"""

import logging
import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import (
    FakeDraftingEngine,
    RecordingSequenceQueue,
    make_campaign,
    make_reviewable_sequence,
)
from factories.core import make_user
from factories.mailbox_connections import make_connected_mailbox
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignStatus, SettingOverrideStatus
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.mail.connection_contracts import GraphAuthError, GraphTransientError
from app.main import app as real_app
from app.notifications import approval_email
from app.notifications.approval_email import (
    REASON_MAILBOX_NOT_CONNECTED,
    REASON_NO_ADMIN_RECIPIENT,
    REASON_QUEUE_UNAVAILABLE,
    SEND_APPROVAL_EMAIL_TASK_NAME,
    ApprovalKind,
    build_approval_email,
    deliver_approval_emails,
    queue_approval_email,
)
from app.notifications.models import ApprovalEmailDelivery
from app.outreach.models import MailboxConnectionStatus


class FakeGraphClient:
    """Stands in for GraphClient: records each send_mail call, or raises a chosen error."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.sent: list[dict[str, str]] = []

    def send_mail(self, *, subject: str, html_body: str, to_address: str) -> None:
        """Record the call (or fail like Microsoft would)."""
        if self.failure is not None:
            raise self.failure
        self.sent.append({"subject": subject, "html_body": html_body, "to_address": to_address})


class FakeQueue:
    """Stands in for the Procrastinate app: records each deferred job, or fails to connect."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.jobs: list[dict[str, object]] = []

    @asynccontextmanager
    async def open_async(self) -> Iterator[None]:
        """Pretend to open the queue connection (or fail like an unreachable database)."""
        if self.fail:
            raise ConnectionError("queue down")
        yield

    def configure_task(self, *, name: str, queueing_lock: str) -> "FakeQueue":
        """Remember the task name and lock; defer_async then records the job."""
        self._name, self._lock = name, queueing_lock
        return self

    async def defer_async(self, **kwargs: object) -> None:
        """Record the job's arguments."""
        self.jobs.append({"name": self._name, "lock": self._lock, **kwargs})


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> FakeQueue:
    """Replace the job queue used by queue_approval_email with an in-memory fake."""
    fake = FakeQueue()
    monkeypatch.setattr(approval_email, "app", fake)
    return fake


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch the approval email path to graph mode (the Mailbox Approval Gate applies)."""
    monkeypatch.setattr(approval_email, "graph_enabled", lambda: True)


def _world(db: Session) -> tuple[User, Campaign, list[User]]:
    """A rep with an approved mailbox, their campaign, and the admins who should be emailed.

    Also adds three people who must NOT be emailed: an inactive admin, a manager and a rep.
    """
    rep = make_user(db, name="Rita Rep", email="rita@example.com")
    campaign = make_campaign(db, owner=rep, name="Spring Push")
    make_connected_mailbox(db, rep, MailboxConnectionStatus.APPROVED)
    admins = [
        make_user(db, role=UserRole.ADMIN, email="a1@example.com"),
        make_user(db, role=UserRole.ADMIN, email="a2@example.com"),
    ]
    make_user(db, role=UserRole.ADMIN, is_active=False, email="gone@example.com")
    make_user(db, role=UserRole.MANAGER, email="mgr@example.com")
    make_user(db, email="other.rep@example.com")
    db.commit()
    return rep, campaign, admins


def _deliver(
    db: Session,
    kind: ApprovalKind,
    campaign: Campaign,
    rep: User,
    client: FakeGraphClient,
    key: str = "k1",
) -> int:
    """Run the job's service with a fake Graph client."""
    return deliver_approval_emails(
        db, kind, campaign.id, rep.id, key, client_factory=lambda _mailbox_id: client
    )


def test_subject_body_and_link_follow_the_spec(db_session: Session) -> None:
    """Subject, rep identity, button and plain-text fallback link are all present."""
    rep, campaign, _ = _world(db_session)

    content = build_approval_email(db_session, ApprovalKind.CAMPAIGN_APPROVAL, campaign, rep)

    link = f"{get_settings().frontend_origin.rstrip('/')}/campaigns/{campaign.id}"
    assert content.subject == (
        "[Approval Required] Campaign approval: Spring Push — requested by Rita Rep"
    )
    assert "Rita Rep" in content.html_body and "rita@example.com" in content.html_body
    assert f'href="{link}"' in content.html_body
    assert "Review &amp; Approve Request" in content.html_body
    assert content.text_body.rstrip().endswith(link)
    assert "Review & Approve Request" in content.text_body


def test_pause_changes_link_goes_to_the_monitor_page(db_session: Session) -> None:
    """Paused-campaign changes link to the monitor page where the admin decides."""
    rep, campaign, _ = _world(db_session)

    content = build_approval_email(db_session, ApprovalKind.PAUSE_CHANGES, campaign, rep)

    assert f"/campaigns/{campaign.id}/monitor" in content.text_body


def test_user_text_is_escaped_and_the_subject_stays_one_line(db_session: Session) -> None:
    """HTML in names or the reason is escaped; a newline in a name cannot break the subject."""
    rep = make_user(db_session, name="<b>Evil</b>\nBcc: x@y.z", email="e@example.com")
    campaign = make_campaign(
        db_session,
        owner=rep,
        name='<script>alert("x")</script>',
        custom_settings_json={"k": 1},
        setting_override_status=SettingOverrideStatus.PENDING_APPROVAL,
        setting_override_reason="<img src=x onerror=1>",
    )

    content = build_approval_email(db_session, ApprovalKind.SETTING_OVERRIDE, campaign, rep)

    assert "<script>" not in content.html_body and "<img" not in content.html_body
    assert (
        "&lt;script&gt;" in content.html_body and "&lt;img src=x onerror=1&gt;" in content.html_body
    )
    assert "<b>Evil</b>" not in content.html_body
    assert "\n" not in content.subject


def test_job_sends_from_the_reps_mailbox_to_each_active_admin_only(
    db_session: Session, graph: None
) -> None:
    """Both active admins get the email; the inactive admin, manager and other rep do not."""
    rep, campaign, admins = _world(db_session)
    client = FakeGraphClient()

    sent = _deliver(db_session, ApprovalKind.LEAD_APPROVAL, campaign, rep, client)

    assert sent == 2
    assert sorted(mail["to_address"] for mail in client.sent) == [
        "a1@example.com",
        "a2@example.com",
    ]
    assert all(mail["subject"].startswith("[Approval Required]") for mail in client.sent)
    stored = db_session.scalars(select(ApprovalEmailDelivery)).all()
    assert {row.admin_id for row in stored} == {admin.id for admin in admins}


def test_admin_is_emailed_at_their_connected_mailbox_not_their_login_email(
    db_session: Session, graph: None
) -> None:
    """Admin a1 has two mailboxes: primary gets the mail; a2 has a revoked one, so login email."""
    rep, campaign, admins = _world(db_session)
    make_connected_mailbox(db_session, admins[0], address="older@alphaleo.test")
    make_connected_mailbox(db_session, admins[0], address="main@alphaleo.test", is_primary=True)
    make_connected_mailbox(
        db_session, admins[1], MailboxConnectionStatus.REVOKED, address="revoked@alphaleo.test"
    )
    db_session.commit()
    client = FakeGraphClient()

    _deliver(db_session, ApprovalKind.LEAD_APPROVAL, campaign, rep, client)

    assert sorted(mail["to_address"] for mail in client.sent) == [
        "a2@example.com",  # only a revoked mailbox: falls back to the login email
        "main@alphaleo.test",  # the primary connected mailbox, not a1@example.com
    ]


def test_a_retried_job_does_not_email_anyone_twice(db_session: Session, graph: None) -> None:
    """Running the same request again sends nothing; a new request key is emailed again."""
    rep, campaign, _ = _world(db_session)
    client = FakeGraphClient()

    first = _deliver(db_session, ApprovalKind.CAMPAIGN_APPROVAL, campaign, rep, client)
    retry = _deliver(db_session, ApprovalKind.CAMPAIGN_APPROVAL, campaign, rep, client)
    later = _deliver(db_session, ApprovalKind.CAMPAIGN_APPROVAL, campaign, rep, client, key="k2")

    assert (first, retry, later) == (2, 0, 2)
    assert len(client.sent) == 4


def test_a_revoked_token_is_logged_and_never_raised(
    db_session: Session, graph: None, caplog: pytest.LogCaptureFixture
) -> None:
    """GraphAuthError: nothing is recorded, no exception, and the log names request and rep."""
    rep, campaign, _ = _world(db_session)
    client = FakeGraphClient(failure=GraphAuthError("reconnect_required"))

    with caplog.at_level(logging.WARNING):
        sent = _deliver(db_session, ApprovalKind.LEAD_APPROVAL, campaign, rep, client, key="req-9")

    assert sent == 0
    assert db_session.scalar(select(func.count()).select_from(ApprovalEmailDelivery)) == 0
    assert "approval_request_id=req-9" in caplog.text and str(rep.id) in caplog.text


def test_a_temporary_graph_error_propagates_so_the_job_retries(
    db_session: Session, graph: None
) -> None:
    """GraphTransientError is raised (Procrastinate retries); nothing is recorded as sent."""
    rep, campaign, _ = _world(db_session)
    client = FakeGraphClient(failure=GraphTransientError("timeout"))

    with pytest.raises(GraphTransientError):
        _deliver(db_session, ApprovalKind.LEAD_APPROVAL, campaign, rep, client)

    assert db_session.scalar(select(func.count()).select_from(ApprovalEmailDelivery)) == 0


def test_queueing_defers_the_job_with_ids_only(db_session: Session, queue: FakeQueue) -> None:
    """With a usable mailbox and admins the job is queued and the notice says so."""
    rep, campaign, _ = _world(db_session)

    notice = queue_approval_email(db_session, ApprovalKind.CAMPAIGN_APPROVAL, campaign, rep)

    assert notice.email_notification_sent is True and notice.reason is None
    (job,) = queue.jobs
    assert job["name"] == SEND_APPROVAL_EMAIL_TASK_NAME
    assert job["campaign_id"] == str(campaign.id) and job["rep_id"] == str(rep.id)
    assert job["kind"] == "campaign_approval" and job["lock"] == job["request_key"]


def test_no_mailbox_means_no_job_and_a_clear_notice(
    db_session: Session, queue: FakeQueue, caplog: pytest.LogCaptureFixture
) -> None:
    """A rep without a mailbox: notice mailbox_not_connected, nothing queued, warning logged."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    make_user(db_session, role=UserRole.ADMIN)

    with caplog.at_level(logging.WARNING):
        notice = queue_approval_email(db_session, ApprovalKind.LEAD_APPROVAL, campaign, rep)

    assert notice.email_notification_sent is False
    assert notice.reason == REASON_MAILBOX_NOT_CONNECTED
    assert queue.jobs == []
    assert "approval_request_id=" in caplog.text and str(rep.id) in caplog.text


def test_a_pending_mailbox_cannot_send_in_graph_mode(
    db_session: Session, queue: FakeQueue, graph: None
) -> None:
    """Graph mode only accepts an approved mailbox; a pending one counts as not connected."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    make_connected_mailbox(db_session, rep, MailboxConnectionStatus.PENDING_APPROVAL)
    make_user(db_session, role=UserRole.ADMIN)

    notice = queue_approval_email(db_session, ApprovalKind.LEAD_APPROVAL, campaign, rep)

    assert notice.reason == REASON_MAILBOX_NOT_CONNECTED and queue.jobs == []


def test_no_other_admin_means_no_job(db_session: Session, queue: FakeQueue) -> None:
    """An admin who is the only admin has nobody to email: notice no_admin_recipient."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    campaign = make_campaign(db_session, owner=admin)
    make_connected_mailbox(db_session, admin)

    notice = queue_approval_email(db_session, ApprovalKind.PAUSE_CHANGES, campaign, admin)

    assert notice.reason == REASON_NO_ADMIN_RECIPIENT and queue.jobs == []


def test_a_queue_failure_is_a_notice_not_an_error(db_session: Session, queue: FakeQueue) -> None:
    """An unreachable queue returns queue_unavailable instead of raising."""
    rep, campaign, _ = _world(db_session)
    queue.fail = True

    notice = queue_approval_email(db_session, ApprovalKind.LEAD_APPROVAL, campaign, rep)

    assert notice.email_notification_sent is False and notice.reason == REASON_QUEUE_UNAVAILABLE


@pytest.fixture
def api(db_session: Session) -> Iterator[FastAPI]:
    """The real app on the test session with a fake drafting engine and queue."""
    engine, regenerate = FakeDraftingEngine(), RecordingSequenceQueue()

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    real_app.dependency_overrides[get_regenerate_queue] = lambda: regenerate
    yield real_app
    real_app.dependency_overrides.clear()


def _signed_in(db: Session, app: FastAPI, user: User) -> CsrfTestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def test_endpoint_saves_the_request_and_reports_a_missing_mailbox(
    db_session: Session, api: FastAPI, queue: FakeQueue
) -> None:
    """Request-approval without a rep mailbox: 200, lead waits, flag false with the reason."""
    rep = make_user(db_session)
    make_user(db_session, role=UserRole.ADMIN)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)

    answer = _signed_in(db_session, api, rep).post(
        f"/campaigns/sequences/{sequence.id}/request-approval"
    )

    assert answer.status_code == 200
    body = answer.json()
    assert body["summary"]["status"] == "waiting_for_approval"
    assert body["email_notification_sent"] is False
    assert body["email_notification_reason"] == REASON_MAILBOX_NOT_CONNECTED


def test_endpoint_queues_the_email_job_when_the_rep_has_a_mailbox(
    db_session: Session, api: FastAPI, queue: FakeQueue
) -> None:
    """Request-approval with a mailbox: flag true and one job for this campaign and rep."""
    rep = make_user(db_session)
    make_user(db_session, role=UserRole.ADMIN)
    make_connected_mailbox(db_session, rep)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)
    db_session.commit()

    answer = _signed_in(db_session, api, rep).post(
        f"/campaigns/sequences/{sequence.id}/request-approval"
    )

    assert answer.status_code == 200 and answer.json()["email_notification_sent"] is True
    (job,) = queue.jobs
    assert job["campaign_id"] == str(campaign.id) and job["detail_id"] == str(sequence.id)
    assert uuid.UUID(str(job["rep_id"])) == rep.id
