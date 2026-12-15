"""Email copy of reply alerts behind a small mailer interface (M6-B2, D-017, D-095, U15).

Needed because a rep who is not in the app must still learn that a reply arrived, while a failed
email must never remove or hide the in-app alert. The mailer is an interface so the real channel
(which mailbox sends alert emails, open item U15) can be plugged in at M7 without touching the
callers; in M6 only the mock exists and it sends nothing, so nothing leaves the machine. Callers
run this after the alert is committed (the notify job), never inside the alert's transaction.
The email holds the alert title and a link only: no lead name, address or reply text.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Final, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.clock import now
from app.core.models import User
from app.notifications.models import Notification, NotificationType

logger = logging.getLogger(__name__)

# Reply alerts (M6-B2 decision 2) and the first SLA reminder of a reply (M6-B3 decision 6; the
# SLA sweep calls this for a reply's first reminder only) are emailed; others stay in-app only.
EMAILED_TYPES: Final = (NotificationType.NEW_REPLY, NotificationType.SLA_REMINDER)


class MailerError(Exception):
    """A mailer could not hand over the email. The only error a mailer raises on purpose."""


@dataclass(frozen=True)
class NotificationEmail:
    """One finished alert email: who gets it, the subject and the plain-text body."""

    to_address: str
    subject: str
    text_body: str


class NotificationMailer(Protocol):
    """Where alert emails go: the mock now, the real channel in M7 (U15)."""

    def send(self, email: NotificationEmail) -> None:
        """Hand the email over.

        Raises:
            MailerError: When the email could not be handed over.
        """
        ...


class MockNotificationMailer:
    """Sends nothing and keeps nothing outside the machine; behaves like a successful channel."""

    def send(self, email: NotificationEmail) -> None:
        """Accept the email without transmitting it (no network, no storage)."""


def get_notification_mailer() -> NotificationMailer:
    """The mailer in use: always the mock in M6; the real channel is added here in M7 (U15)."""
    return MockNotificationMailer()


def build_notification_email(to_address: str, notification: Notification) -> NotificationEmail:
    """Build the email of one alert: the title as subject, and the title plus full link as body.

    Args:
        to_address: The recipient user's email address.
        notification: The alert; its title already holds no lead data.

    Returns:
        The email. The link is absolute (frontend origin plus the alert's in-app path) and is left
        out when the alert has no link.
    """
    lines = [notification.title]
    if notification.link:
        lines.append(
            f"Open it here: {get_settings().frontend_origin.rstrip('/')}{notification.link}"
        )
    return NotificationEmail(
        to_address=to_address, subject=notification.title, text_body="\n".join(lines)
    )


def email_notification(
    db: Session, notification: Notification, mailer: NotificationMailer | None = None
) -> bool:
    """Send the email copy of one alert and record `emailed_at`; never touch the alert otherwise.

    Skips (returns False) an alert already emailed, of a type that is not emailed, or whose user
    is missing or inactive. A MailerError is logged (ids and error class only, no address) and
    leaves `emailed_at` empty. Under the mock mailer `emailed_at` means "handed to the mailer",
    not delivered. Never commits: the caller owns the transaction.

    Args:
        db: Open session.
        notification: The alert to email.
        mailer: Where to send; the configured mailer when omitted.

    Returns:
        True when the email was handed over and `emailed_at` was set.
    """
    if notification.emailed_at is not None or notification.type not in EMAILED_TYPES:
        return False
    user = db.get(User, notification.user_id)
    if user is None or not user.is_active:
        return False
    try:
        (mailer or get_notification_mailer()).send(
            build_notification_email(user.email, notification)
        )
    except MailerError as error:
        logger.warning(
            "notification email failed: notification %s, %s", notification.id, type(error).__name__
        )
        return False
    notification.emailed_at = now()
    db.flush()
    return True


def email_reply_alerts(
    db: Session, inbound_message_id: uuid.UUID, mailer: NotificationMailer | None = None
) -> int:
    """Email every not-yet-emailed `new_reply` alert of one reply (called after they are saved).

    Args:
        db: Open session; the caller commits.
        inbound_message_id: The reply the alerts are about.
        mailer: Where to send; the configured mailer when omitted.

    Returns:
        How many emails were handed over.
    """
    alerts = db.scalars(
        select(Notification).where(
            Notification.type == NotificationType.NEW_REPLY,
            Notification.inbound_message_id == inbound_message_id,
            Notification.emailed_at.is_(None),
        )
    ).all()
    return sum(email_notification(db, alert, mailer) for alert in alerts)
