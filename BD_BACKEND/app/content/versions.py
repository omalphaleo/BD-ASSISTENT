"""Version snapshots and change recording for voice, profiles and structures (M4-A2, D-112).

Needed because every admin change (and every restore) must leave a ConfigVersion row and one audit
event, and the three editing services would otherwise each repeat that. Also holds the small
pieces they share: the two errors the routes map to 404 and 422, and the permission re-check.
The snapshots keep full values so admins can read the history; the audit row never holds text,
only the kind, ids, field names and the version number.
"""

import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.content.config_schemas import ConfigVersionListResponse, ConfigVersionResponse
from app.content.models import ConfigType, ConfigVersion
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission


class ConfigNotFoundError(Exception):
    """The voice, profile or structure does not exist (for example the defaults were not seeded)."""


class ConfigValidationError(Exception):
    """An edit breaks a content rule; the message is fixed text that is safe to show.

    The message never repeats what the admin typed.
    """


def require_permission(actor: User, permission: Permission) -> None:
    """Re-check a capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def snapshot_config(
    db: Session,
    config_type: ConfigType,
    config_id: uuid.UUID,
    snapshot: Mapping[str, object],
    created_by: uuid.UUID | None,
) -> ConfigVersion:
    """Save the next version of one setting and flush it; the caller commits.

    The caller must already hold the setting's row lock (the services load it FOR UPDATE), so
    two concurrent edits cannot both read the same latest number; the unique constraint on
    (config_type, config_id, version_number) is the backstop.

    Args:
        db: Session of the caller's transaction.
        config_type: Which kind of setting this is.
        config_id: Primary key of the voice, profile or structure row.
        snapshot: The full values to remember (JSON-serialisable).
        created_by: The acting admin, or None for the seed.

    Returns:
        The new ConfigVersion, numbered one above the previous latest (1 for the first).
    """
    latest = db.scalar(
        select(func.max(ConfigVersion.version_number)).where(
            ConfigVersion.config_type == config_type, ConfigVersion.config_id == config_id
        )
    )
    version = ConfigVersion(
        config_type=config_type,
        config_id=config_id,
        version_number=(latest or 0) + 1,
        snapshot=dict(snapshot),
        created_by=created_by,
    )
    db.add(version)
    db.flush()
    return version


def record_config_change(
    db: Session,
    *,
    action: AuditAction,
    actor: User,
    config_type: ConfigType,
    config_id: uuid.UUID,
    snapshot: Mapping[str, object],
    changed_fields: Sequence[str] | None = None,
    ip_address: str | None = None,
) -> ConfigVersion:
    """Snapshot one change and write its audit row; the caller commits.

    Args:
        db: Session of the caller's transaction.
        action: CONTENT_CONFIG_UPDATED for an edit, CONTENT_CONFIG_RESTORED for a restore (a
            restore reuses an existing version with the same values instead of adding one).
        actor: The admin who made the change.
        config_type: Which kind of setting changed.
        config_id: Primary key of the changed row.
        snapshot: The values after the change.
        changed_fields: Names of the fields an edit changed (None for a restore).
        ip_address: Client address, if known.

    Returns:
        The new ConfigVersion (or, for a restore to known values, the existing one).
    """
    # A restore whose values are already in the history adds no copy: that version simply
    # becomes the current one (the list marks it by matching the live values). Only a restore
    # to values the history has never held saves a new version. The audit row is written either
    # way and names the version that is now current.
    existing = (
        find_matching_version(db, config_type, config_id, snapshot)
        if action is AuditAction.CONTENT_CONFIG_RESTORED
        else None
    )
    version = existing or snapshot_config(db, config_type, config_id, snapshot, actor.id)
    summary: dict[str, object] = {"kind": config_type.value, "version": version.version_number}
    if changed_fields is not None:
        summary["changed_fields"] = sorted(changed_fields)
    record(
        db,
        action=action,
        actor_user_id=actor.id,
        object_type=config_type.value,
        object_id=str(config_id),
        summary=summary,
        ip_address=ip_address,
    )
    return version


def find_matching_version(
    db: Session, config_type: ConfigType, config_id: uuid.UUID, snapshot: Mapping[str, object]
) -> ConfigVersion | None:
    """The newest saved version whose values equal the given ones, or None.

    Used so a restore whose result already exists in the history does not add a duplicate row.
    """
    rows = db.scalars(
        select(ConfigVersion)
        .where(ConfigVersion.config_type == config_type, ConfigVersion.config_id == config_id)
        .order_by(ConfigVersion.version_number.desc())
    )
    return next((row for row in rows if row.snapshot == dict(snapshot)), None)


def list_versions(
    db: Session,
    actor: User,
    config_type: ConfigType,
    config_id: uuid.UUID,
    live_snapshot: Mapping[str, object] | None = None,
) -> ConfigVersionListResponse:
    """The version history of one setting, newest first (every role may read, D-113).

    Args:
        live_snapshot: The setting's values right now; the newest version with equal values is
            reported as `current_version` (None when the caller passes nothing or none matches).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    require_permission(actor, Permission.VIEW_CONTENT_CONFIG)
    rows = db.scalars(
        select(ConfigVersion)
        .where(ConfigVersion.config_type == config_type, ConfigVersion.config_id == config_id)
        .order_by(ConfigVersion.version_number.desc())
    ).all()
    versions = [
        ConfigVersionResponse(
            version_number=row.version_number,
            created_by=row.created_by,
            created_at=row.created_at,
            snapshot=row.snapshot if isinstance(row.snapshot, dict) else {},
        )
        for row in rows
    ]
    current = None
    if live_snapshot is not None:
        # Rows are newest first, so the first equal one is the newest.
        current = next(
            (row.version_number for row in rows if row.snapshot == dict(live_snapshot)), None
        )
    return ConfigVersionListResponse(
        versions=versions, total=len(versions), current_version=current
    )


def load_version_snapshot(
    db: Session, config_type: ConfigType, config_id: uuid.UUID, version_number: int
) -> dict[str, object]:
    """The saved values of one version, so an admin can restore them (D-112).

    Args:
        db: Session of the caller's transaction.
        config_type: Which kind of setting the version belongs to.
        config_id: Primary key of the voice, profile or structure row.
        version_number: The version the admin picked (1 is the oldest).

    Returns:
        A copy of the version's snapshot.

    Raises:
        ConfigNotFoundError: the setting has no such version.
    """
    row = db.scalars(
        select(ConfigVersion).where(
            ConfigVersion.config_type == config_type,
            ConfigVersion.config_id == config_id,
            ConfigVersion.version_number == version_number,
        )
    ).first()
    if row is None or not isinstance(row.snapshot, dict):
        raise ConfigNotFoundError
    return dict(row.snapshot)
