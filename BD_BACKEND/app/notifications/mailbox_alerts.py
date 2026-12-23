"""Mailbox alerts: who is told when a mailbox connection needs action or changes (M7-B4).

Needed so Admins learn that a Rep's mailbox waits for approval and so the owner learns of an
approval, rejection, revocation or a failed Microsoft consent, without opening the app (plan 11.4,
D-095 style recipients). The alert job (mailbox_tasks.py) calls notify_mailbox_event() with only
ids and the event, so everything else is read from stored rows. Titles hold at most the connecting
Rep's name: never a mailbox address, token, admin note or lead data. This module only writes the
in-app alert; its email copy is sent later by the periodic sweep in email_delivery.py (T-626).
Never commits: the caller owns the transaction.
"""

import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import User, UserRole
from app.mail.connection_contracts import MailboxEvent
from app.notifications.models import Notification, NotificationType
from app.notifications.services import notify
from app.outreach.models import Mailbox

# Where the bell takes the reader. The Rep's own screen (/mailboxes) is built in M7-B5.
ADMIN_LINK: Final = "/admin/mailboxes"
OWNER_LINK: Final = "/mailboxes"

# Used when the connecting user has no display name yet (users.name is optional).
FALLBACK_REP_NAME: Final = "A Rep"

_DECISION_TITLES: Final = {
    MailboxEvent.APPROVED: "Your mailbox was approved",
    MailboxEvent.REJECTED: "Your mailbox was rejected",
    MailboxEvent.REVOKED: "Your mailbox was revoked",
}
_RECONNECT_TITLE: Final = "Your mailbox needs to be reconnected"


def pending_approval_title(rep_name: str | None) -> str:
    """Bell text for Admins: the Rep's name only, never the mailbox address."""
    return f"{rep_name or FALLBACK_REP_NAME} connected a mailbox and is waiting for approval"


def _add_once(
    db: Session,
    *,
    user_id: uuid.UUID,
    type: NotificationType,
    title: str,
    link: str,  # noqa: A002
) -> bool:
    """Add an alert unless the user already has an unread one with the same type, title and link.

    This is the per-event dedupe: a repeated or retried job adds nothing while the first alert is
    still unread, and a later identical event alerts again once it has been read.

    Returns:
        True when an alert was added.
    """
    unread = db.scalar(
        select(Notification.id).where(
            Notification.user_id == user_id,
            Notification.type == type,
            Notification.title == title,
            Notification.link == link,
            Notification.read_at.is_(None),
        )
    )
    if unread is not None:
        return False
    notify(db, user_id=user_id, type=type, title=title, link=link)
    return True


def _alert_admins(db: Session, owner: User | None) -> int:
    """Tell every active admin that a Rep's mailbox waits for approval."""
    title = pending_approval_title(owner.name if owner else None)
    admin_ids = db.scalars(
        select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True))
    ).all()
    return sum(
        _add_once(
            db,
            user_id=admin_id,
            type=NotificationType.MAILBOX_PENDING_APPROVAL,
            title=title,
            link=ADMIN_LINK,
        )
        for admin_id in admin_ids
    )


def notify_mailbox_event(
    db: Session,
    mailbox_id: uuid.UUID,
    event: MailboxEvent,
    actor_user_id: uuid.UUID | None = None,
) -> int:
    """Create the alerts for one mailbox event, once per recipient while unread.

    The alert describes the event, not the mailbox's current status: a job that was queued before a
    later change still reports its own event. The mailbox row is locked (FOR UPDATE) so two jobs
    for the same mailbox run one after the other and cannot both insert.

    Recipients: `connected_pending` goes to every active Admin; approved, rejected and revoked go
    to the active owner, except when the owner made the decision themselves (no self-alert);
    `needs_reconnect` always goes to the active owner (a system event has no actor).

    Args:
        db: Open session; the caller owns the transaction and commits.
        mailbox_id: The mailbox the event is about.
        event: What happened.
        actor_user_id: The admin who decided or the user who connected; None for system events.

    Returns:
        How many alerts were added. 0 also when the mailbox no longer exists or nobody can be told.
    """
    mailbox = db.scalar(select(Mailbox).where(Mailbox.id == mailbox_id).with_for_update())
    if mailbox is None:
        return 0
    owner = db.get(User, mailbox.owner_id) if mailbox.owner_id else None

    if event == MailboxEvent.CONNECTED_PENDING:
        return _alert_admins(db, owner)

    if owner is None or not owner.is_active:
        return 0
    if event == MailboxEvent.NEEDS_RECONNECT:
        notification_type, title = NotificationType.MAILBOX_NEEDS_RECONNECT, _RECONNECT_TITLE
    else:
        if actor_user_id == owner.id:
            return 0
        notification_type, title = NotificationType.MAILBOX_DECIDED, _DECISION_TITLES[event]
    return int(
        _add_once(db, user_id=owner.id, type=notification_type, title=title, link=OWNER_LINK)
    )
