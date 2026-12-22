"""Bell alert for an unsubscribe email that could not be matched to a lead (D-080, T-661).

Needed because such a sender (an alias, or a forwarded email) is not opted out automatically, so
a person has to read the mailbox and add the opt-out by hand. Importing this module registers it
with the mail poller's hook (mail/reply_contracts.py), so the alert is written in the poll's own
transaction and mail still never imports notifications. reply_tasks imports it for the worker.

The one alert whose text holds an address: the sender's. No subject or body is kept (D-016).
"""

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.models import User, UserRole
from app.mail.reply_contracts import register_unmatched_unsubscribe_alert
from app.notifications.models import Notification, NotificationType
from app.notifications.services import TITLE_LIMIT
from app.outreach.models import Mailbox

# Leads > Opt-outs, where the opt-out is added by hand.
OPT_OUTS_LINK: Final = "/opt-outs"
_ALERT_ID_NAMESPACE: Final = uuid.UUID("b4a0c1f6-2d7e-4a59-8a1c-5f3e9d207b64")


def unmatched_unsubscribe_title(sender_address: str) -> str:
    """The bell text, cut to the column length (the address comes first, so it is kept)."""
    title = (
        f"Unsubscribe request from {sender_address}. We could not match it to a lead. "
        "Check your mailbox and add the opt-out by hand."
    )
    return title[:TITLE_LIMIT]


def _recipient_ids(db: Session, mailbox_id: uuid.UUID) -> list[uuid.UUID]:
    """The mailbox owner; every active admin when it is shared or its owner is inactive."""
    mailbox = db.get(Mailbox, mailbox_id)
    owner = db.get(User, mailbox.owner_id) if mailbox is not None and mailbox.owner_id else None
    if owner is not None and owner.is_active:
        return [owner.id]
    return list(
        db.scalars(select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True)))
    )


def notify_unmatched_unsubscribe(
    db: Session,
    *,
    mailbox_id: uuid.UUID,
    internet_message_id: str,
    sender_address: str,
    received_at: datetime,
) -> int:
    """Alert the mailbox owner once about this email; never commits.

    Nothing about the email is stored except the alert, so a repeat poll is recognised by the
    alert's id, derived from the recipient, the mailbox and the Message-ID.

    Args:
        db: Session of the poll; the caller commits.
        mailbox_id: The mailbox that received the email.
        internet_message_id: The email's Message-ID, used only to build the alert id.
        sender_address: The normalized From address.
        received_at: When the email arrived; becomes the alert's time.

    Returns:
        How many alerts were added (0 for an email already alerted).
    """
    added = 0
    for user_id in _recipient_ids(db, mailbox_id):
        alert_id = uuid.uuid5(_ALERT_ID_NAMESPACE, f"{user_id}:{mailbox_id}:{internet_message_id}")
        if db.get(Notification, alert_id) is not None:
            continue
        alert = Notification(
            id=alert_id,
            user_id=user_id,
            type=NotificationType.UNMATCHED_UNSUBSCRIBE,
            title=unmatched_unsubscribe_title(sender_address),
            link=OPT_OUTS_LINK,
            # A sender's clock can run ahead; read_at must never be earlier than created_at.
            created_at=min(received_at, now()),
        )
        try:
            # Savepoint: a concurrent identical insert wins and the poll carries on.
            with db.begin_nested():
                db.add(alert)
                db.flush()
        except IntegrityError:
            if db.get(Notification, alert_id) is None:
                raise
            continue
        added += 1
    return added


register_unmatched_unsubscribe_alert(notify_unmatched_unsubscribe)
