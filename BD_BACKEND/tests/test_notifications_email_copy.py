"""Tests of the email copy of reply alerts (M6-B2, D-017, D-095, M6 decisions 2 to 5).

Needed because a failed email must never remove the in-app alert, an alert must be emailed at
most once, and the email must hold only the alert title and a link. Real PostgreSQL, synthetic
rows; fake mailers stand in for the channel that M7 will provide (U15), so nothing is sent.
"""

from factories.core import make_user
from factories.mail import make_inbound_message
from factories.notifications import make_notification
from sqlalchemy.orm import Session

from app.notifications.email_delivery import (
    MailerError,
    MockNotificationMailer,
    NotificationEmail,
    build_notification_email,
    email_notification,
    email_reply_alerts,
    get_notification_mailer,
)
from app.notifications.models import NotificationType


class _RecordingMailer:
    """Stands in for the real channel: remembers every email it was handed."""

    def __init__(self) -> None:
        self.sent: list[NotificationEmail] = []

    def send(self, email: NotificationEmail) -> None:
        self.sent.append(email)


class _FailingMailer:
    """Stands in for a channel that is down: always raises the mailer's own error."""

    def send(self, email: NotificationEmail) -> None:
        raise MailerError("channel down")


def test_a_successful_send_sets_emailed_at_and_keeps_the_alert(db_session: Session) -> None:
    """The email is handed over once, emailed_at is set, and the alert stays unread."""
    user = make_user(db_session)
    alert = make_notification(db_session, user=user, title="New reply in campaign X: interested")
    mailer = _RecordingMailer()

    assert email_notification(db_session, alert, mailer) is True

    assert alert.emailed_at is not None and alert.read_at is None
    assert [m.to_address for m in mailer.sent] == [user.email]


def test_a_failing_mailer_leaves_the_alert_untouched(db_session: Session) -> None:
    """A MailerError is swallowed: emailed_at stays empty, the alert is intact, no exception."""
    alert = make_notification(db_session)

    assert email_notification(db_session, alert, _FailingMailer()) is False

    assert alert.emailed_at is None and alert.read_at is None
    assert db_session.get(type(alert), alert.id) is alert


def test_an_already_emailed_alert_is_not_emailed_again(db_session: Session) -> None:
    """Idempotent: the second call sends nothing."""
    alert = make_notification(db_session)
    mailer = _RecordingMailer()

    assert email_notification(db_session, alert, mailer) is True
    assert email_notification(db_session, alert, mailer) is False
    assert len(mailer.sent) == 1


def test_an_inactive_user_is_skipped(db_session: Session) -> None:
    """A deactivated user gets no email and emailed_at stays empty."""
    alert = make_notification(db_session, user=make_user(db_session, is_active=False))
    mailer = _RecordingMailer()

    assert email_notification(db_session, alert, mailer) is False
    assert mailer.sent == [] and alert.emailed_at is None


def test_every_alert_type_is_emailed_except_the_approval_job_ones(db_session: Session) -> None:
    """T-626: a failed send is emailed; a campaign approval request is left to its own job."""
    failed = make_notification(db_session, type=NotificationType.FAILED_SEND)
    approval = make_notification(db_session, type=NotificationType.APPROVAL_REQUESTED)
    mailer = _RecordingMailer()

    assert email_notification(db_session, failed, mailer) is True
    assert email_notification(db_session, approval, mailer) is False
    assert len(mailer.sent) == 1


def test_the_email_holds_only_the_title_and_an_absolute_link(db_session: Session) -> None:
    """Subject is the title; body is the title plus frontend origin and link; no lead data."""
    reply = make_inbound_message(db_session)
    alert = make_notification(
        db_session,
        title="New reply in campaign X: interested",
        link=f"/replies/{reply.id}",
        inbound_message_id=reply.id,
    )

    email = build_notification_email("rep@example.com", alert)

    assert email.subject == alert.title
    assert f"/replies/{reply.id}" in email.text_body and "http" in email.text_body
    assert reply.from_address not in email.subject + email.text_body


def test_an_alert_without_a_link_gets_a_body_of_the_title_only(db_session: Session) -> None:
    """No link means no 'Open it here' line."""
    alert = make_notification(db_session, title="Something", link=None)

    assert build_notification_email("rep@example.com", alert).text_body == "Something"


def test_email_reply_alerts_emails_every_unsent_alert_of_the_reply(db_session: Session) -> None:
    """Both recipients are emailed; a second run emails nobody."""
    reply = make_inbound_message(db_session)
    make_notification(db_session, inbound_message_id=reply.id)
    make_notification(db_session, inbound_message_id=reply.id)
    make_notification(db_session)  # another reply's alert: must not be emailed
    mailer = _RecordingMailer()

    assert email_reply_alerts(db_session, reply.id, mailer) == 2
    assert email_reply_alerts(db_session, reply.id, mailer) == 0
    assert len(mailer.sent) == 2


def test_the_mock_mailer_sends_nothing_and_is_the_default(db_session: Session) -> None:
    """The configured mailer is the mock, and a send under it still sets emailed_at."""
    alert = make_notification(db_session)

    assert isinstance(get_notification_mailer(db_session), MockNotificationMailer)
    assert email_notification(db_session, alert) is True
    assert alert.emailed_at is not None
