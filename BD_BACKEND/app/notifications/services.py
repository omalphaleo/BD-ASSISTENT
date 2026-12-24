"""Notification services: notify(), the failed-send alert and the bell's list and read state.

Needed because a send that uses up its retries (D-097) must tell the rep who owns the campaign,
and the send pipeline (outreach) has to write that alert in the same transaction as the `failed`
status so it can never be lost or doubled; the bell then shows and clears it. This is the only
notifications module outreach may import (ARCHITECTURE.md, M5-A7 decision 8; guarded by
tests/test_m5_imports.py), so it must never import dashboard.py. notify() and
notify_failed_send never commit (the caller owns the transaction); only the mark-read functions
do, because only the API calls them. Alerts hold ids and the campaign name only: no recipient
address, email text or lead data. M6 adds the other alert types on top of notify()
(M5-A10 decision 5).
"""

import uuid
from typing import Final

from sqlalchemy import desc, func, select, update
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.core.clock import now
from app.core.models import User, UserRole
from app.notifications.models import Notification, NotificationType
from app.outreach.models import OutreachMessage

# Where the bell takes the rep: the Outbox lists the failed message with its attempts.
FAILED_SEND_LINK: Final = "/outbox"
TITLE_LIMIT: Final = 255  # notifications.title is VARCHAR(255)
DEFAULT_LIST_LIMIT: Final = 20  # the bell shows the latest 20 alerts (M5-A10 decision 4)


class NotificationNotFoundError(Exception):
    """The alert does not exist or belongs to another user (the two look the same on purpose)."""


def notify(
    db: Session,
    *,
    user_id: uuid.UUID,
    type: NotificationType,  # noqa: A002 - mirrors the column name
    title: str,
    link: str | None = None,
    campaign_id: uuid.UUID | None = None,
    outreach_message_id: uuid.UUID | None = None,
    inbound_message_id: uuid.UUID | None = None,
) -> Notification:
    """Add one unread in-app alert for the user and flush it (no commit).

    Args:
        db: Open session; the caller owns the transaction and commits.
        user_id: The user who will see the alert in the bell.
        type: The alert kind.
        title: Short text for the bell; cut to the column length. It must hold no recipient
            address, email text or lead detail.
        link: In-app path the bell opens, if any.
        campaign_id: Campaign the alert is about, if any.
        outreach_message_id: Queue row the alert is about, if any.
        inbound_message_id: Reply the alert is about, if any (M6).

    Returns:
        The new notification.
    """
    notification = Notification(
        user_id=user_id,
        type=type,
        title=title[:TITLE_LIMIT],
        link=link,
        campaign_id=campaign_id,
        outreach_message_id=outreach_message_id,
        inbound_message_id=inbound_message_id,
    )
    db.add(notification)
    db.flush()
    return notification


def notify_campaign_paused(db: Session, campaign: Campaign, title: str, *, once: bool) -> None:
    """Alert the campaign owner that the campaign is paused and needs a new time slot.

    Args:
        db: Open session; the caller owns the transaction and commits.
        campaign: The paused campaign.
        title: Full alert text (campaign name, status, reason and the action needed).
        once: Add nothing while an unread alert with the same text exists for this campaign.
    """
    if once and db.scalar(
        select(Notification.id)
        .where(
            Notification.type == NotificationType.CAMPAIGN_AUTO_PAUSED,
            Notification.campaign_id == campaign.id,
            Notification.title == title[:TITLE_LIMIT],
            Notification.read_at.is_(None),
        )
        .limit(1)
    ):
        return
    notify(
        db,
        user_id=campaign.owner_id,
        type=NotificationType.CAMPAIGN_AUTO_PAUSED,
        title=title,
        link=f"/campaigns/{campaign.id}",
        campaign_id=campaign.id,
    )


def notify_failed_send(db: Session, message: OutreachMessage) -> Notification | None:
    """Alert the owner of the message's campaign that this email could not be sent.

    Idempotent: a second call for the same message returns None and adds nothing, so a repeated
    failure path or a recovery run never produces two alerts.

    Args:
        db: Open session; the caller owns the transaction and commits.
        message: The queue row that is now `failed`.

    Returns:
        The new notification, or None when one already exists for this message.
    """
    already = db.scalar(
        select(Notification.id).where(
            Notification.type == NotificationType.FAILED_SEND,
            Notification.outreach_message_id == message.id,
        )
    )
    if already is not None:
        return None
    campaign = db.get(Campaign, message.campaign_id)
    # The queue row's campaign is a CASCADE parent, so it exists while the row does.
    assert campaign is not None
    return notify(
        db,
        user_id=campaign.owner_id,
        type=NotificationType.FAILED_SEND,
        title=f"An email could not be sent in campaign {campaign.name}",
        link=FAILED_SEND_LINK,
        campaign_id=campaign.id,
        outreach_message_id=message.id,
    )


def notify_approval_requested(db: Session, campaign: Campaign) -> int:
    """Alert every active admin that a rep asked for approval of a campaign's drafts (T-222).

    One alert per admin per request: a second call while an unread alert for the same campaign
    exists adds nothing, so a repeated request never piles up bell entries. The title holds the
    campaign name only, never lead or email text.

    Args:
        db: Open session; the caller owns the transaction and commits.
        campaign: The campaign whose drafts await approval.

    Returns:
        How many new alerts were added.
    """
    admin_ids = db.scalars(
        select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True))
    ).all()
    added = 0
    for admin_id in admin_ids:
        unread = db.scalar(
            select(Notification.id).where(
                Notification.user_id == admin_id,
                Notification.type == NotificationType.APPROVAL_REQUESTED,
                Notification.campaign_id == campaign.id,
                Notification.read_at.is_(None),
            )
        )
        if unread is not None:
            continue
        notify(
            db,
            user_id=admin_id,
            type=NotificationType.APPROVAL_REQUESTED,
            title=f"Approval requested for campaign {campaign.name}",
            link=f"/campaigns/{campaign.id}",
            campaign_id=campaign.id,
        )
        added += 1
    return added


def notify_setting_override_requested(db: Session, campaign: Campaign) -> int:
    """Alert every active admin that a rep asked for custom sending settings (T-358).

    Same dedupe as notify_approval_requested: a repeated request while an unread alert for the
    campaign exists adds nothing. The title holds the campaign name only.

    Returns:
        How many new alerts were added.
    """
    admin_ids = db.scalars(
        select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True))
    ).all()
    added = 0
    for admin_id in admin_ids:
        unread = db.scalar(
            select(Notification.id).where(
                Notification.user_id == admin_id,
                Notification.type == NotificationType.OVERRIDE_REQUESTED,
                Notification.campaign_id == campaign.id,
                Notification.read_at.is_(None),
            )
        )
        if unread is not None:
            continue
        notify(
            db,
            user_id=admin_id,
            type=NotificationType.OVERRIDE_REQUESTED,
            title=f"Custom sending settings need approval for campaign {campaign.name}",
            link=f"/campaigns/{campaign.id}",
            campaign_id=campaign.id,
        )
        added += 1
    return added


def notify_changes_submitted(db: Session, campaign: Campaign) -> int:
    """Alert every active admin that a paused campaign's changes await approval (T-253).

    The title holds the campaign name only, never the rep's notes or email text.

    Returns:
        How many alerts were added.
    """
    admin_ids = db.scalars(
        select(User.id).where(User.role == UserRole.ADMIN, User.is_active.is_(True))
    ).all()
    for admin_id in admin_ids:
        notify(
            db,
            user_id=admin_id,
            type=NotificationType.CHANGES_SUBMITTED,
            title=f"Changes to paused campaign {campaign.name} await approval",
            link=f"/campaigns/{campaign.id}/monitor",
            campaign_id=campaign.id,
        )
    return len(admin_ids)


def notify_changes_decided(db: Session, campaign: Campaign, *, approved: bool) -> None:
    """Tell the campaign's owner an admin approved or sent back the paused-campaign changes."""
    verdict = "approved" if approved else "sent back"
    notify(
        db,
        user_id=campaign.owner_id,
        type=NotificationType.CHANGES_DECIDED,
        title=f"Changes to campaign {campaign.name} {verdict}",
        link=f"/campaigns/{campaign.id}/monitor",
        campaign_id=campaign.id,
    )


def notify_setting_override_decided(db: Session, campaign: Campaign, *, approved: bool) -> None:
    """Tell the campaign's owner that an admin approved or rejected the custom settings."""
    verdict = "approved" if approved else "rejected"
    notify(
        db,
        user_id=campaign.owner_id,
        type=NotificationType.OVERRIDE_DECIDED,
        title=f"Custom sending settings {verdict} for campaign {campaign.name}",
        link=f"/campaigns/{campaign.id}",
        campaign_id=campaign.id,
    )


def list_notifications(
    db: Session,
    actor: User,
    *,
    limit: int = DEFAULT_LIST_LIMIT,
    notification_type: NotificationType | None = None,
) -> tuple[list[Notification], int]:
    """The actor's newest alerts and unread count, optionally limited by type."""
    type_filter = Notification.type == notification_type if notification_type is not None else True
    items = list(
        db.scalars(
            select(Notification)
            .where(Notification.user_id == actor.id, type_filter)
            .order_by(desc(Notification.created_at), desc(Notification.id))
            .limit(limit)
        )
    )
    unread = db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.user_id == actor.id,
            Notification.read_at.is_(None),
            type_filter,
        )
    )
    return items, unread or 0


def mark_read(db: Session, actor: User, notification_id: uuid.UUID) -> Notification:
    """Mark one of the actor's alerts read and commit; an already read alert keeps its time.

    Raises:
        NotificationNotFoundError: no such alert, or it belongs to another user.
    """
    notification = db.get(Notification, notification_id)
    if notification is None or notification.user_id != actor.id:
        raise NotificationNotFoundError
    if notification.read_at is None:
        notification.read_at = now()
        db.commit()
    return notification


def mark_all_read(db: Session, actor: User) -> int:
    """Mark every unread alert of the actor read, commit, and return how many changed."""
    result = db.execute(
        update(Notification)
        .where(Notification.user_id == actor.id, Notification.read_at.is_(None))
        .values(read_at=now())
    )
    db.commit()
    return result.rowcount or 0
