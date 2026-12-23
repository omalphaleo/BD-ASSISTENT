"""Reply alerts: who is told about a new reply, and with what words (M6-B1, D-095).

Needed because a rep must learn of a reply within minutes without opening the app (D-032, D-095).
The notify job (reply_tasks.py) calls notify_new_reply() with only the reply's id, so everything
else is read from the stored rows. Admins get no individual alert (D-095); out-of-office
replies get none either (M6 decision 4). Titles hold the campaign name and the category only,
never an address, lead name or reply text. Never commits: the caller owns the transaction.
"""

import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.core.models import User
from app.leads.models import Person
from app.mail.models import (
    InboundMessage,
    MailThread,
    ReplyCategory,
    ReplyClassification,
)
from app.notifications.models import Notification, NotificationType
from app.notifications.services import notify

# Replies that stop the sequence quietly or need a human label use the "label" wording (D-094).
LABEL_CATEGORIES: Final = frozenset({ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED})
# Out-of-office is recorded on the timeline only: no alert, no SLA (M6 decision 4). "Other" is
# only ever set by a person handling the reply and triggers nothing (T-675).
QUIET_CATEGORIES: Final = frozenset({ReplyCategory.OUT_OF_OFFICE, ReplyCategory.OTHER})

_CATEGORY_WORDS: Final = {
    ReplyCategory.INTERESTED: "interested",
    ReplyCategory.NOT_NOW: "not now",
    ReplyCategory.NOT_INTERESTED: "not interested",
    ReplyCategory.WRONG_PERSON: "wrong person",
    ReplyCategory.UNSUBSCRIBE: "unsubscribe",
}


def reply_alert_title(campaign_name: str, category: ReplyCategory) -> str:
    """Build the bell text: the campaign name and the category, nothing about the lead.

    Args:
        campaign_name: Name of the campaign the reply belongs to.
        category: The stored category of the reply.

    Returns:
        "Label this reply in campaign X" for unclear and unclassified replies, otherwise
        "New reply in campaign X: <category>".
    """
    if category in LABEL_CATEGORIES:
        return f"Label this reply in campaign {campaign_name}"
    return f"New reply in campaign {campaign_name}: {_CATEGORY_WORDS[category]}"


def _recipient_ids(db: Session, campaign: Campaign, person_id: uuid.UUID) -> list[uuid.UUID]:
    """The campaign owner plus the lead owner when different; inactive or missing users dropped."""
    lead_owner_id = db.scalar(select(Person.owner_id).where(Person.id == person_id))
    candidates = [campaign.owner_id]
    if lead_owner_id is not None and lead_owner_id != campaign.owner_id:
        candidates.append(lead_owner_id)
    return list(
        db.scalars(select(User.id).where(User.id.in_(candidates), User.is_active.is_(True)))
    )


def notify_new_reply(db: Session, inbound_message_id: uuid.UUID) -> int:
    """Alert the campaign owner and the lead owner about one stored reply, once each.

    Idempotent per user and reply: a retried job adds nothing. The reply row is locked
    (FOR UPDATE) so two jobs for the same reply cannot both insert.

    Args:
        db: Open session; the caller owns the transaction and commits.
        inbound_message_id: The stored reply.

    Returns:
        How many alerts were added. 0 also when the reply or its classification is missing
        (for example after erase-person, D-099), for out-of-office, or when nobody can be told.
    """
    # Lock the reply so concurrent jobs for it run one after the other.
    inbound = db.scalar(
        select(InboundMessage).where(InboundMessage.id == inbound_message_id).with_for_update()
    )
    category = db.scalar(
        select(ReplyClassification.category).where(
            ReplyClassification.inbound_message_id == inbound_message_id
        )
    )
    if inbound is None or category is None or category in QUIET_CATEGORIES:
        return 0
    thread = db.get(MailThread, inbound.thread_id)
    campaign = db.get(Campaign, thread.campaign_id) if thread else None
    if thread is None or campaign is None:
        return 0

    title = reply_alert_title(campaign.name, category)
    added = 0
    for user_id in _recipient_ids(db, campaign, thread.person_id):
        already = db.scalar(
            select(Notification.id).where(
                Notification.user_id == user_id,
                Notification.type == NotificationType.NEW_REPLY,
                Notification.inbound_message_id == inbound_message_id,
            )
        )
        if already is not None:
            continue
        notify(
            db,
            user_id=user_id,
            type=NotificationType.NEW_REPLY,
            title=title,
            link=f"/replies/{inbound_message_id}",
            campaign_id=campaign.id,
            inbound_message_id=inbound_message_id,
        )
        added += 1
    return added
