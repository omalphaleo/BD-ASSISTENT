"""Mailbox administration (M5-A1) and a rep's choice of mailbox per campaign.

Admin side: list, create, edit, set owner, activate and deactivate. Rep side: one rep may own
several mailboxes under one Rep ID, list them and assign one to each of their own campaigns
before it starts (D-002, D-013; requirement update 2026-12-07).

Needed because every queued email is sent from a mailbox (D-002, D-013) and only the admin may
add or change one (`MANAGE_MAILBOXES`). A mailbox is never deleted, only deactivated, so its send
history stays intact; deactivating one that a running or paused campaign still uses is refused,
so a live send is never left without a sender. Routes in settings_api.py are thin wrappers.
Audit rows hold the mailbox id and the changed field names, never addresses.

A mailbox its owner disconnected (T-665) is `not_connected` with a `mailbox.disconnected` audit
event. The row alone looks like one added by hand for mock mode, so the append-only audit log is
what tells them apart. Such a mailbox cannot be activated or approved until it is reconnected.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign, CampaignStatus
from app.campaigns.services import CampaignNotFoundError
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission, is_owner
from app.outreach.mailbox_gate import is_sendable, require_sendable
from app.outreach.models import Mailbox, MailboxConnectionStatus
from app.outreach.settings import EMAIL_FORMAT, MAX_EMAIL_LENGTH

# Campaigns in these states still send or will resume sending, so their mailbox must stay active.
LIVE_CAMPAIGN_STATUSES = (CampaignStatus.RUNNING, CampaignStatus.PAUSED)

# Before the campaign starts nothing is queued, so its mailbox can still change; once it runs,
# its planned emails already belong to one mailbox (and the admin guards deactivation).
MAILBOX_EDITABLE_CAMPAIGN_STATUSES = (
    CampaignStatus.DRAFT,
    CampaignStatus.GENERATING,
    CampaignStatus.AWAITING_REVIEW,
    CampaignStatus.APPROVED,
)


class MailboxNotFoundError(Exception):
    """No mailbox has that id."""


class MailboxAddressError(Exception):
    """The address is not a valid email address."""


class MailboxAddressTakenError(Exception):
    """A mailbox with that address already exists."""


class MailboxOwnerError(Exception):
    """The chosen owner does not exist or is not an active user."""


class MailboxInUseError(Exception):
    """A running or paused campaign still sends from this mailbox, so it cannot be deactivated."""


class MailboxNotUsableError(Exception):
    """The mailbox is missing, inactive or not one of the rep's own, so it cannot send."""


class MailboxDisconnectedError(Exception):
    """The owner disconnected this mailbox, so only reconnecting can bring it back."""


# Shown by both routes that refuse a disconnected mailbox (activate and approve).
DISCONNECTED_MESSAGE = "This mailbox is disconnected. The owner must connect it again."


class CampaignMailboxLockedError(Exception):
    """The campaign already started (or finished), so its mailbox can no longer change."""


@dataclass(frozen=True, slots=True)
class MailboxChanges:
    """The fields an edit may change. `set_fields` names the ones the caller actually sent,
    because "no owner" (None) and "leave the owner alone" must not look the same.
    """

    display_name: str | None = None
    owner_id: uuid.UUID | None = None
    is_active: bool | None = None
    set_fields: frozenset[str] = field(default_factory=frozenset)


def _require(actor: User) -> None:
    """Re-check MANAGE_MAILBOXES inside the service.

    Raises:
        PermissionDeniedError: the actor may not manage mailboxes.
    """
    if not has_permission(actor, Permission.MANAGE_MAILBOXES):
        raise PermissionDeniedError


def _check_owner(db: Session, owner_id: uuid.UUID) -> None:
    """Raise MailboxOwnerError unless the user exists and is active (any role may own one)."""
    owner = db.get(User, owner_id)
    if owner is None or not owner.is_active:
        raise MailboxOwnerError


def disconnected_ids(db: Session, rows: Sequence[Mailbox]) -> set[uuid.UUID]:
    """The ids among `rows` that their owner disconnected and has not connected again.

    A reconnect moves the status off `not_connected`, so an old disconnect event no longer counts.
    One query for any number of rows.
    """
    unconnected = {
        str(row.id): row.id
        for row in rows
        if row.connection_status == MailboxConnectionStatus.NOT_CONNECTED
    }
    if not unconnected:
        return set()
    found = db.scalars(
        select(AuditLog.object_id).where(
            AuditLog.action == AuditAction.MAILBOX_DISCONNECTED,
            AuditLog.object_type == "mailbox",
            AuditLog.object_id.in_(list(unconnected)),
        )
    )
    return {unconnected[object_id] for object_id in found if object_id is not None}


def list_mailboxes(db: Session, actor: User) -> list[Mailbox]:
    """Every mailbox, oldest first (admin only).

    Raises:
        PermissionDeniedError: the actor may not manage mailboxes.
    """
    _require(actor)
    return list(db.scalars(select(Mailbox).order_by(Mailbox.created_at, Mailbox.address)))


def create_mailbox(
    db: Session,
    actor: User,
    address: str,
    *,
    display_name: str | None = None,
    owner_id: uuid.UUID | None = None,
    is_active: bool = True,
    ip_address: str | None = None,
) -> Mailbox:
    """Add a mailbox (admin only). The address is stored trimmed and lowercase and is unique.

    Raises:
        PermissionDeniedError: the actor may not manage mailboxes.
        MailboxAddressError: the address is not a valid email address.
        MailboxAddressTakenError: a mailbox with that address exists.
        MailboxOwnerError: the owner is not an active user.
    """
    _require(actor)
    cleaned = address.strip().lower()
    if len(cleaned) > MAX_EMAIL_LENGTH or not EMAIL_FORMAT.match(cleaned):
        raise MailboxAddressError
    if owner_id is not None:
        _check_owner(db, owner_id)
    mailbox = Mailbox(
        address=cleaned, display_name=display_name, owner_id=owner_id, is_active=is_active
    )
    try:
        # A savepoint, so a duplicate address does not poison the caller's transaction.
        with db.begin_nested():
            db.add(mailbox)
    except IntegrityError as error:
        raise MailboxAddressTakenError from error
    record(
        db,
        action=AuditAction.MAILBOX_CREATED,
        actor_user_id=actor.id,
        object_type="mailbox",
        object_id=str(mailbox.id),
        summary={"owner_set": owner_id is not None, "is_active": is_active},
        ip_address=ip_address,
    )
    db.commit()
    return mailbox


def _live_campaign_uses(db: Session, mailbox_id: uuid.UUID) -> bool:
    """True when a running or paused campaign names this mailbox."""
    statement = (
        select(Campaign.id)
        .where(Campaign.mailbox_id == mailbox_id, Campaign.status.in_(LIVE_CAMPAIGN_STATUSES))
        .limit(1)
    )
    return db.scalars(statement).first() is not None


def update_mailbox(
    db: Session,
    actor: User,
    mailbox_id: uuid.UUID,
    changes: MailboxChanges,
    *,
    ip_address: str | None = None,
) -> Mailbox:
    """Change a mailbox's display name, owner or active flag (admin only).

    The address never changes. Nothing is written or audited when the request changes nothing.

    Raises:
        PermissionDeniedError: the actor may not manage mailboxes.
        MailboxNotFoundError: no mailbox has that id.
        MailboxOwnerError: the new owner is not an active user.
        MailboxInUseError: deactivating while a running or paused campaign uses the mailbox.
        MailboxDisconnectedError: activating a mailbox its owner disconnected.
    """
    _require(actor)
    mailbox = db.scalars(select(Mailbox).where(Mailbox.id == mailbox_id).with_for_update()).first()
    if mailbox is None:
        raise MailboxNotFoundError
    # Refused even when the flag is already on: a disconnect leaves `is_active` as it was.
    activating = "is_active" in changes.set_fields and changes.is_active is True
    if activating and disconnected_ids(db, [mailbox]):
        raise MailboxDisconnectedError
    wanted: dict[str, object] = {
        name: getattr(changes, name)
        for name in ("display_name", "owner_id", "is_active")
        if name in changes.set_fields
    }
    changed = [name for name, value in wanted.items() if getattr(mailbox, name) != value]
    if not changed:
        return mailbox
    if "owner_id" in changed and wanted["owner_id"] is not None:
        _check_owner(db, wanted["owner_id"])  # type: ignore[arg-type]
    if "is_active" in changed and wanted["is_active"] is False:
        if _live_campaign_uses(db, mailbox.id):
            raise MailboxInUseError
    for name in changed:
        setattr(mailbox, name, wanted[name])
    db.flush()
    record(
        db,
        action=AuditAction.MAILBOX_UPDATED,
        actor_user_id=actor.id,
        object_type="mailbox",
        object_id=str(mailbox.id),
        summary={"fields": changed},
        ip_address=ip_address,
    )
    db.commit()
    return mailbox


def list_own_mailboxes(
    db: Session, actor: User, *, include_unapproved: bool = False
) -> list[Mailbox]:
    """The rep's own active mailboxes, oldest first: the choices offered when creating a campaign.

    By default only mailboxes the Mailbox Approval Gate allows are returned, so callers can treat
    every item as selectable. `include_unapproved` also returns pending, rejected, revoked and
    unconnected ones (with their `connection_status`) so the wizard can explain why one is not
    offered (M7-B1). The gate is off in mock mode, so nothing is filtered there.

    Raises:
        PermissionDeniedError: the actor may not create campaigns (only a rep may).
    """
    if not has_permission(actor, Permission.CREATE_CAMPAIGN):
        raise PermissionDeniedError
    statement = (
        select(Mailbox)
        .where(Mailbox.owner_id == actor.id, Mailbox.is_active.is_(True))
        .order_by(Mailbox.created_at, Mailbox.id)
    )
    owned = list(db.scalars(statement))
    if include_unapproved:
        return owned
    return [mailbox for mailbox in owned if is_sendable(mailbox)]


def assign_campaign_mailbox(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    mailbox_id: uuid.UUID,
    *,
    ip_address: str | None = None,
) -> Campaign:
    """Set which of the rep's own mailboxes sends the campaign (before it starts).

    The actor must be a rep who owns the campaign, and the mailbox must be active and owned by
    that same rep, so a campaign can never send from an address the rep does not hold. Assigning
    the mailbox already set changes and audits nothing.

    Raises:
        PermissionDeniedError: the actor may not create campaigns.
        CampaignNotFoundError: no such campaign, or it is another rep's.
        CampaignMailboxLockedError: the campaign is running, paused or finished.
        MailboxNotUsableError: the mailbox is missing, inactive or not the rep's own.
        MailboxNotApprovedError: the gate is on and the rep's own mailbox is not approved.
    """
    if not has_permission(actor, Permission.CREATE_CAMPAIGN):
        raise PermissionDeniedError
    campaign = db.get(Campaign, campaign_id, with_for_update=True)
    if campaign is None or not is_owner(actor, campaign.owner_id):
        raise CampaignNotFoundError
    if campaign.status not in MAILBOX_EDITABLE_CAMPAIGN_STATUSES:
        raise CampaignMailboxLockedError
    mailbox = db.get(Mailbox, mailbox_id)
    if mailbox is None or not mailbox.is_active or mailbox.owner_id != actor.id:
        raise MailboxNotUsableError
    # After the ownership check, so another user's mailbox never reveals its status (M7-B1).
    require_sendable(mailbox)
    if campaign.mailbox_id == mailbox.id:
        return campaign
    campaign.mailbox_id = mailbox.id
    db.flush()
    record(
        db,
        action=AuditAction.CAMPAIGN_MAILBOX_ASSIGNED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"mailbox_id": str(mailbox.id)},
        ip_address=ip_address,
    )
    db.commit()
    return campaign
