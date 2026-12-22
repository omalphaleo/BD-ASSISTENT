"""Email copy of every in-app alert behind a small mailer interface (M6-B2, D-017, D-095, T-626).

Needed because a user who is not in the app must still learn that something needs them (a reply,
a failed send, a mailbox waiting for approval...), while a failed email must never remove or hide
the in-app alert. The mailer is an interface: the mock sends nothing (MAIL_PROVIDER=mock); the
Graph mailer sends from the one approved mailbox named by NOTIFICATION_MAILBOX_ADDRESS. Reply and
SLA alerts are emailed right after they are saved; every other alert is picked up by
`email_pending_alerts`, the periodic sweep (alert_email_tasks.py). Callers run this after the alert
is committed, never inside the alert's transaction. The email holds the alert title and a link
only: no lead name, address or reply text.
"""

import html
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.clock import now
from app.core.models import User
from app.mail.connection_contracts import GraphError, graph_enabled, is_sendable
from app.mail.graph_tokens import client_for_mailbox
from app.notifications.models import Notification, NotificationType
from app.outreach.models import Mailbox

logger = logging.getLogger(__name__)

# These three are already emailed to the admins by the approval-request job
# (approval_email.py), with richer text, so the generic copy must skip them or admins would get
# two emails per request.
EMAILED_BY_APPROVAL_JOB: Final = (
    NotificationType.APPROVAL_REQUESTED,
    NotificationType.OVERRIDE_REQUESTED,
    NotificationType.CHANGES_SUBMITTED,
)
# Every other alert type gets an email copy (T-626).
EMAILED_TYPES: Final = tuple(t for t in NotificationType if t not in EMAILED_BY_APPROVAL_JOB)

# The sweep leaves an alert alone for this long so it never races the inline email that reply and
# SLA alerts send right after they are saved (which would mean two emails).
SWEEP_MIN_AGE: Final = timedelta(minutes=2)
# Alerts older than this are never emailed late (for example after a mailbox was configured days
# after the alert), because a stale "needs approval" email would mislead.
SWEEP_MAX_AGE: Final = timedelta(hours=24)
# Per run; the next run (one minute later) takes the rest.
SWEEP_BATCH_SIZE: Final = 100


class MailerError(Exception):
    """A mailer could not hand over the email. The only error a mailer raises on purpose."""


@dataclass(frozen=True)
class NotificationEmail:
    """One finished alert email: who gets it, the subject and the plain-text body."""

    to_address: str
    subject: str
    text_body: str


class NotificationMailer(Protocol):
    """Where alert emails go: the mock, or the Graph mailer when MAIL_PROVIDER=graph."""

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


class StaffMailClient(Protocol):
    """The one GraphClient method used here (keeps this module off mail.graph_client)."""

    def send_mail(self, *, subject: str, html_body: str, to_address: str) -> None:
        """Send one HTML email from the mailbox the client acts as."""
        ...


class GraphNotificationMailer:
    """Sends alert emails through Microsoft Graph from the configured notification mailbox."""

    def __init__(
        self, db: Session, client_factory: Callable[[uuid.UUID], StaffMailClient] | None = None
    ) -> None:
        """Create a mailer.

        Args:
            db: Session used to look up the sender mailbox (read only).
            client_factory: Builds the GraphClient acting as a mailbox; defaults to
                `client_for_mailbox`, looked up at call time so tests can replace it.
        """
        self._db = db
        self._client_factory = client_factory

    def _sender_mailbox_id(self) -> uuid.UUID:
        """The id of the active, approved mailbox whose address is NOTIFICATION_MAILBOX_ADDRESS.

        Raises:
            MailerError: If the setting is empty or no such sendable mailbox exists.
        """
        address = get_settings().notification_mailbox_address
        if address is None:
            raise MailerError("notification_mailbox_not_configured")
        mailbox = self._db.scalar(
            select(Mailbox).where(
                func.lower(Mailbox.address) == address.lower(), Mailbox.is_active.is_(True)
            )
        )
        if mailbox is None or not is_sendable(mailbox.connection_status):
            raise MailerError("notification_mailbox_not_sendable")
        return mailbox.id

    def send(self, email: NotificationEmail) -> None:
        """Send the email from the notification mailbox.

        Raises:
            MailerError: No sendable notification mailbox, or Microsoft refused or failed (the
                alert then stays un-emailed and the sweep retries it, within its age limit).
        """
        mailbox_id = self._sender_mailbox_id()
        factory = self._client_factory or client_for_mailbox
        # Escape everything: the title can hold a person's name, which must never become markup.
        html_body = "<br>".join(html.escape(line) for line in email.text_body.splitlines())
        try:
            factory(mailbox_id).send_mail(
                subject=email.subject, html_body=html_body, to_address=email.to_address
            )
        except GraphError as error:
            # Error class only: no Microsoft detail, address or token can reach a log.
            raise MailerError(type(error).__name__) from None


def get_notification_mailer(db: Session) -> NotificationMailer:
    """The mailer in use: the Graph mailer when MAIL_PROVIDER=graph, else the mock (T-626).

    Args:
        db: Session the Graph mailer uses to find its sender mailbox.
    """
    return GraphNotificationMailer(db) if graph_enabled() else MockNotificationMailer()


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
    is missing or inactive. A MailerError is logged (ids and error reason only, no address) and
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
        (mailer or get_notification_mailer(db)).send(
            build_notification_email(user.email, notification)
        )
    except MailerError as error:
        logger.warning(
            "notification email failed: notification %s, reason=%s", notification.id, error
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


def email_pending_alerts(db: Session, mailer: NotificationMailer | None = None) -> int:
    """Email the copy of every recent alert that has none yet (the periodic sweep, T-626).

    Picks alerts of an emailed type, for active users, with no `emailed_at`, created between
    SWEEP_MAX_AGE and SWEEP_MIN_AGE ago, oldest first, at most SWEEP_BATCH_SIZE per run. Commits
    after each email so a crash never re-sends one already handed over. The run stops at the first
    failure: if the sender mailbox is missing or refused, every other alert would fail the same
    way, so retrying one minute later is enough and the log is not flooded.

    Args:
        db: Open session; this function commits.
        mailer: Where to send; the configured mailer when omitted.

    Returns:
        How many emails were handed over in this run.
    """
    current = now()
    pending = db.scalars(
        select(Notification)
        .join(User, User.id == Notification.user_id)
        .where(
            Notification.emailed_at.is_(None),
            Notification.type.in_(EMAILED_TYPES),
            User.is_active.is_(True),
            Notification.created_at <= current - SWEEP_MIN_AGE,
            Notification.created_at >= current - SWEEP_MAX_AGE,
        )
        .order_by(Notification.created_at)
        .limit(SWEEP_BATCH_SIZE)
    ).all()
    chosen = mailer or get_notification_mailer(db)
    sent = 0
    for alert in pending:
        if not email_notification(db, alert, chosen):
            break  # a mailer failure (users are already filtered to active ones)
        db.commit()
        sent += 1
    return sent
