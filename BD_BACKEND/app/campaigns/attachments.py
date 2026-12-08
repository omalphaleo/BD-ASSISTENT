"""Add, list, remove and read the files sent with a campaign's first email (T-218).

Needed so the owning rep and any admin can attach documents to a campaign, with every rule in
one tested place: allowlisted types and content checks (attachment_rules), at most 5 files and
10 MB in total, the lock once the campaign is running or completed, and the admin sign-off
that every change clears, so the campaign cannot start, resume or send until an admin approves
the new file list (D-090, D-091). The routes in attachments_api.py and the mail sender are thin
callers. Bytes live on disk under the upload directory, never in the database or an email body.
"""

import hashlib
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.attachment_rules import (
    MAX_ATTACHMENTS,
    MAX_TOTAL_BYTES,
    AttachmentRejectedError,
    AttachmentRejectionKind,
    detect_extension,
    sanitise_filename,
    validate_content,
)
from app.campaigns.models import (
    Campaign,
    CampaignAttachment,
    CampaignStatus,
)
from app.campaigns.services import CampaignNotFoundError, can_view_campaign
from app.campaigns.signoff import clear_campaign_approvals
from app.config import get_settings
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError, is_owner

# Files can change while the campaign is still being prepared or paused; once it is running,
# completed or cancelled they are locked so every sent email carried the approved files.
LOCKED_STATUSES = (CampaignStatus.RUNNING, CampaignStatus.COMPLETED, CampaignStatus.CANCELLED)
STORAGE_SUBDIR = "attachments"
# Attachments go only with the first email (T-218); follow-ups carry none.
ATTACHMENT_STEP = 1
UNREADABLE_MESSAGE = "An attached file is missing or changed since it was approved."


class AttachmentNotFoundError(Exception):
    """No such attachment on this campaign."""


class AttachmentsLockedError(Exception):
    """The campaign is running, completed or cancelled, so its files can no longer change."""


class AttachmentUnreadableError(Exception):
    """A stored file is missing or its hash no longer matches what was approved."""


def _storage_dir() -> Path:
    """The directory attachments are stored in (a subfolder of the shared upload volume)."""
    return Path(get_settings().upload_dir) / STORAGE_SUBDIR


def _path_for(storage_key: str) -> Path:
    """The file path of a server-generated key; refuses anything that is not a plain file name."""
    if Path(storage_key).name != storage_key or not storage_key:
        raise AttachmentUnreadableError(UNREADABLE_MESSAGE)
    return _storage_dir() / storage_key


def _write_file(storage_key: str, content: bytes) -> None:
    """Write the bytes under the key through a temporary file so a reader never sees half a file."""
    directory = _storage_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = _path_for(storage_key)
    temp = directory / f".tmp-{secrets.token_hex(8)}"
    try:
        temp.write_bytes(content)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def _delete_file(storage_key: str) -> None:
    """Remove a stored file; a missing file is not an error."""
    _path_for(storage_key).unlink(missing_ok=True)


def read_attachment_bytes(attachment: CampaignAttachment) -> bytes:
    """The stored bytes of one attachment, checked against the hash recorded at upload.

    Used by the sender, so a file that was swapped or deleted on disk is never sent.

    Raises:
        AttachmentUnreadableError: The file is missing or its SHA-256 differs.
    """
    try:
        content = _path_for(attachment.storage_key).read_bytes()
    except OSError as error:
        raise AttachmentUnreadableError(UNREADABLE_MESSAGE) from error
    if hashlib.sha256(content).hexdigest() != attachment.sha256:
        raise AttachmentUnreadableError(UNREADABLE_MESSAGE)
    return content


def _load_campaign(
    db: Session, actor: User, campaign_id: uuid.UUID, *, lock: bool = False
) -> Campaign:
    """Load a campaign the actor may see.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
    """
    statement = select(Campaign).where(Campaign.id == campaign_id)
    campaign = db.scalars(statement.with_for_update() if lock else statement).one_or_none()
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    return campaign


def _require_editable(actor: User, campaign: Campaign) -> None:
    """The owner or an admin may change files, and only while the campaign is not locked.

    Raises:
        PermissionDeniedError: A manager, or a rep who does not own the campaign.
        AttachmentsLockedError: The campaign is running, completed or cancelled.
    """
    if not (actor.role is UserRole.ADMIN or is_owner(actor, campaign.owner_id)):
        raise PermissionDeniedError
    if campaign.status in LOCKED_STATUSES:
        raise AttachmentsLockedError


@dataclass(frozen=True, slots=True)
class AttachmentListing:
    """A campaign's files and whether they can still change."""

    items: Sequence[CampaignAttachment]
    editable: bool


def list_attachments(db: Session, actor: User, campaign_id: uuid.UUID) -> AttachmentListing:
    """The campaign's files in upload order (visible to the owner, managers and admins).

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
    """
    campaign = _load_campaign(db, actor, campaign_id)
    items = db.scalars(
        select(CampaignAttachment)
        .where(CampaignAttachment.campaign_id == campaign_id)
        .order_by(CampaignAttachment.created_at, CampaignAttachment.id)
    ).all()
    return AttachmentListing(items, campaign.status not in LOCKED_STATUSES)


def get_attachment(
    db: Session, actor: User, campaign_id: uuid.UUID, attachment_id: uuid.UUID
) -> CampaignAttachment:
    """One attachment of a campaign the actor may see.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        AttachmentNotFoundError: No such attachment on that campaign.
    """
    _load_campaign(db, actor, campaign_id)
    attachment = db.get(CampaignAttachment, attachment_id)
    if attachment is None or attachment.campaign_id != campaign_id:
        raise AttachmentNotFoundError
    return attachment


def add_attachment(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    raw_name: str,
    content: bytes,
    *,
    ip_address: str | None = None,
) -> CampaignAttachment:
    """Validate and store one file, clear the admin sign-off and audit the change. Commits.

    Args:
        db: Open session.
        actor: The owning rep or an admin.
        campaign_id: The campaign the file is attached to.
        raw_name: The file name the browser sent (sanitised before it is stored).
        content: The whole file.
        ip_address: Client address for the audit event, if known.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        PermissionDeniedError: A manager, or a rep who does not own the campaign.
        AttachmentsLockedError: The campaign is running, completed or cancelled.
        AttachmentRejectedError: Wrong type, unsafe content, a link, more than 5 files or more
            than 10 MB in total.
    """
    campaign = _load_campaign(db, actor, campaign_id, lock=True)
    _require_editable(actor, campaign)
    extension = detect_extension(raw_name)
    count, total = db.execute(
        select(func.count(), func.coalesce(func.sum(CampaignAttachment.size_bytes), 0)).where(
            CampaignAttachment.campaign_id == campaign.id
        )
    ).one()
    if count >= MAX_ATTACHMENTS:
        raise AttachmentRejectedError(
            AttachmentRejectionKind.TOO_MANY,
            f"A campaign can have at most {MAX_ATTACHMENTS} files.",
        )
    if not content or total + len(content) > MAX_TOTAL_BYTES:
        raise AttachmentRejectedError(
            AttachmentRejectionKind.TOO_LARGE,
            "The files of a campaign can total at most 10 MB.",
        )
    kind = validate_content(content, extension)
    storage_key = f"{uuid.uuid4().hex}.{kind.extension}"
    attachment = CampaignAttachment(
        campaign_id=campaign.id,
        filename=sanitise_filename(raw_name, kind.extension),
        content_type=kind.content_type,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        storage_key=storage_key,
        created_by_id=actor.id,
    )
    _write_file(storage_key, content)
    try:
        db.add(attachment)
        clear_campaign_approvals(db, campaign, actor, ip_address)
        db.flush()
        record(
            db,
            action=AuditAction.CAMPAIGN_ATTACHMENT_ADDED,
            actor_user_id=actor.id,
            object_type="campaign",
            object_id=str(campaign.id),
            summary={
                "attachment_id": str(attachment.id),
                "filename": attachment.filename,
                "size_bytes": attachment.size_bytes,
                "sha256": attachment.sha256,
                "scan_status": attachment.scan_status.value,
            },
            ip_address=ip_address,
        )
        db.commit()
    except Exception:
        db.rollback()
        _delete_file(storage_key)  # never leave an unreferenced file behind
        raise
    return attachment


def remove_attachment(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    attachment_id: uuid.UUID,
    *,
    ip_address: str | None = None,
) -> None:
    """Delete one file, clear the admin sign-off and audit the change. Commits.

    Messages already sent keep what they carried; unsent emails stop carrying the file because
    the sender reads the list at send time.

    Raises:
        CampaignNotFoundError: No such campaign, or it is another rep's.
        PermissionDeniedError: A manager, or a rep who does not own the campaign.
        AttachmentsLockedError: The campaign is running, completed or cancelled.
        AttachmentNotFoundError: No such attachment on that campaign.
    """
    campaign = _load_campaign(db, actor, campaign_id, lock=True)
    _require_editable(actor, campaign)
    attachment = db.get(CampaignAttachment, attachment_id)
    if attachment is None or attachment.campaign_id != campaign.id:
        raise AttachmentNotFoundError
    storage_key = attachment.storage_key
    summary = {
        "attachment_id": str(attachment.id),
        "filename": attachment.filename,
        "sha256": attachment.sha256,
    }
    db.delete(attachment)
    clear_campaign_approvals(db, campaign, actor, ip_address)
    record(
        db,
        action=AuditAction.CAMPAIGN_ATTACHMENT_REMOVED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary=summary,
        ip_address=ip_address,
    )
    db.commit()
    _delete_file(storage_key)  # after the commit: a failed commit must keep the file


def attachments_for_step(
    db: Session, campaign_id: uuid.UUID, step: int
) -> list[CampaignAttachment]:
    """The files the email of this step carries: all of them for step 1, none for follow-ups."""
    if step != ATTACHMENT_STEP:
        return []
    return list(
        db.scalars(
            select(CampaignAttachment)
            .where(CampaignAttachment.campaign_id == campaign_id)
            .order_by(CampaignAttachment.created_at, CampaignAttachment.id)
        )
    )


def attachment_names_for_step(db: Session, campaign_id: uuid.UUID, step: int) -> tuple[str, ...]:
    """The file names check 7 may accept as "an attachment is mentioned" for this email."""
    return tuple(item.filename for item in attachments_for_step(db, campaign_id, step))


__all__ = [
    "AttachmentListing",
    "AttachmentNotFoundError",
    "AttachmentUnreadableError",
    "AttachmentsLockedError",
    "add_attachment",
    "attachment_names_for_step",
    "attachments_for_step",
    "get_attachment",
    "list_attachments",
    "read_attachment_bytes",
    "remove_attachment",
]
