"""Tests for the email copy of every alert: the periodic sweep and the Graph notification mailer.

Needed to prove that every alert type except the three already emailed by the approval job gets
an email, that the sweep waits out the inline-email race window, never emails an alert twice or
a stale one, stops at the first mailer failure, and that the Graph mailer sends only from the
configured approved mailbox and escapes the title. Microsoft is replaced by in-memory fakes;
the database is real PostgreSQL and all data is synthetic (T-626).
"""

import pytest
from factories.core import make_user
from factories.mailbox_connections import make_connected_mailbox
from factories.notifications import make_notification
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.clock import now
from app.mail.connection_contracts import GraphAuthError
from app.notifications import email_delivery
from app.notifications.email_delivery import (
    SWEEP_MAX_AGE,
    SWEEP_MIN_AGE,
    GraphNotificationMailer,
    MailerError,
    NotificationEmail,
    email_pending_alerts,
)
from app.notifications.models import NotificationType
from app.outreach.models import MailboxConnectionStatus

SENDER_ADDRESS = "alerts@example.com"
OLD_ENOUGH = SWEEP_MIN_AGE * 2  # past the race window, well inside the age limit


class _RecordingMailer:
    """Stands in for the channel: remembers every email, or fails every send."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[NotificationEmail] = []

    def send(self, email: NotificationEmail) -> None:
        """Record the email, or raise the mailer's own error."""
        if self.fail:
            raise MailerError("channel down")
        self.sent.append(email)


class _FakeGraphClient:
    """Stands in for GraphClient: records send_mail calls, or raises a chosen Graph error."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.calls: list[dict[str, str]] = []

    def send_mail(self, *, subject: str, html_body: str, to_address: str) -> None:
        """Record the call (or fail like Microsoft would)."""
        if self.failure is not None:
            raise self.failure
        self.calls.append({"subject": subject, "html_body": html_body, "to": to_address})


@pytest.fixture
def sender_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin NOTIFICATION_MAILBOX_ADDRESS so a developer's own .env cannot change the outcome."""
    settings = get_settings().model_copy(update={"notification_mailbox_address": SENDER_ADDRESS})
    monkeypatch.setattr(email_delivery, "get_settings", lambda: settings)


def _alert(db: Session, age=OLD_ENOUGH, **overrides: object):  # noqa: ANN001, ANN202
    """An unread alert created `age` ago."""
    return make_notification(db, created_at=now() - age, **overrides)


def test_sweep_emails_a_mailbox_alert_and_marks_it(db_session: Session) -> None:
    """A mailbox-pending alert (never emailed before T-626) is sent once and gets emailed_at."""
    admin = make_user(db_session)
    alert = _alert(db_session, user=admin, type=NotificationType.MAILBOX_PENDING_APPROVAL)
    mailer = _RecordingMailer()

    assert email_pending_alerts(db_session, mailer) == 1
    assert email_pending_alerts(db_session, mailer) == 0  # second run: already emailed

    assert alert.emailed_at is not None
    assert [m.to_address for m in mailer.sent] == [admin.email]


@pytest.mark.parametrize(
    "alert_type",
    [t for t in NotificationType if t in email_delivery.EMAILED_TYPES],
)
def test_sweep_emails_every_emailed_type(db_session: Session, alert_type: NotificationType) -> None:
    """Each alert type outside the approval-job set is emailed by the sweep."""
    _alert(db_session, type=alert_type)
    mailer = _RecordingMailer()

    assert email_pending_alerts(db_session, mailer) == 1


@pytest.mark.parametrize("alert_type", email_delivery.EMAILED_BY_APPROVAL_JOB)
def test_sweep_skips_types_the_approval_job_emails(
    db_session: Session, alert_type: NotificationType
) -> None:
    """Approval, override and pause-change requests are not emailed twice."""
    _alert(db_session, type=alert_type)
    mailer = _RecordingMailer()

    assert email_pending_alerts(db_session, mailer) == 0
    assert mailer.sent == []


def test_sweep_waits_for_the_inline_window_and_drops_stale_alerts(db_session: Session) -> None:
    """A fresh alert is left to the inline email; one older than the age limit is never sent."""
    _alert(db_session, age=SWEEP_MIN_AGE / 2)
    _alert(db_session, age=SWEEP_MAX_AGE * 2)
    mailer = _RecordingMailer()

    assert email_pending_alerts(db_session, mailer) == 0
    assert mailer.sent == []


def test_sweep_skips_inactive_users(db_session: Session) -> None:
    """A deactivated user gets nothing and does not block other alerts."""
    _alert(db_session, user=make_user(db_session, is_active=False))
    live = _alert(db_session)
    mailer = _RecordingMailer()

    assert email_pending_alerts(db_session, mailer) == 1
    assert live.emailed_at is not None


def test_sweep_stops_at_the_first_failure_and_keeps_alerts_pending(db_session: Session) -> None:
    """A failing channel sends nothing, leaves emailed_at empty and tries once, not per alert."""
    alerts = [_alert(db_session) for _ in range(3)]
    mailer = _RecordingMailer(fail=True)

    assert email_pending_alerts(db_session, mailer) == 0
    assert all(alert.emailed_at is None for alert in alerts)


def test_graph_mailer_sends_from_the_configured_approved_mailbox(
    db_session: Session, sender_setting: None
) -> None:
    """The email leaves through the mailbox whose address is NOTIFICATION_MAILBOX_ADDRESS."""
    owner = make_user(db_session)
    mailbox = make_connected_mailbox(db_session, owner, address=SENDER_ADDRESS)
    client = _FakeGraphClient()
    used: list[object] = []
    mailer = GraphNotificationMailer(
        db_session, lambda mailbox_id: (used.append(mailbox_id), client)[1]
    )

    mailer.send(NotificationEmail("admin@example.com", "Subject", "Line one\nLine two"))

    assert used == [mailbox.id]
    assert client.calls == [
        {"subject": "Subject", "html_body": "Line one<br>Line two", "to": "admin@example.com"}
    ]


def test_graph_mailer_escapes_the_body(db_session: Session, sender_setting: None) -> None:
    """A title with markup is sent as text, never as HTML."""
    make_connected_mailbox(db_session, make_user(db_session), address=SENDER_ADDRESS)
    client = _FakeGraphClient()
    mailer = GraphNotificationMailer(db_session, lambda _id: client)

    mailer.send(NotificationEmail("a@example.com", "S", "<script>x</script>"))

    assert client.calls[0]["html_body"] == "&lt;script&gt;x&lt;/script&gt;"


def test_graph_mailer_without_a_setting_or_sendable_mailbox_fails_cleanly(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No address configured, or a mailbox that is not approved, raises MailerError."""
    unset = get_settings().model_copy(update={"notification_mailbox_address": None})
    monkeypatch.setattr(email_delivery, "get_settings", lambda: unset)
    email = NotificationEmail("a@example.com", "S", "B")
    with pytest.raises(MailerError, match="not_configured"):
        GraphNotificationMailer(db_session, lambda _id: _FakeGraphClient()).send(email)

    pending = get_settings().model_copy(update={"notification_mailbox_address": SENDER_ADDRESS})
    monkeypatch.setattr(email_delivery, "get_settings", lambda: pending)
    make_connected_mailbox(
        db_session,
        make_user(db_session),
        MailboxConnectionStatus.PENDING_APPROVAL,
        address=SENDER_ADDRESS,
    )
    with pytest.raises(MailerError, match="not_sendable"):
        GraphNotificationMailer(db_session, lambda _id: _FakeGraphClient()).send(email)


def test_graph_failure_becomes_a_mailer_error_without_detail(
    db_session: Session, sender_setting: None
) -> None:
    """A revoked token surfaces as MailerError carrying only the error class."""
    make_connected_mailbox(db_session, make_user(db_session), address=SENDER_ADDRESS)
    client = _FakeGraphClient(failure=GraphAuthError("secret detail"))
    mailer = GraphNotificationMailer(db_session, lambda _id: client)

    with pytest.raises(MailerError) as caught:
        mailer.send(NotificationEmail("a@example.com", "S", "B"))

    assert str(caught.value) == "GraphAuthError"
