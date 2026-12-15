"""The reply confidence threshold: read it, and let an admin change it (D-094).

Needed because a classification below the threshold becomes "unclear" and goes to a rep
(default 0.7, adjustable by an admin). Triage reads it through read_confidence_threshold() and
passes it to the classifier; the settings screen (M6-B5) reads the state and saves through
write_confidence_threshold(). One row in the `settings` table, versioned like the sending
limits; a missing or unusable row means the default, and no row is seeded.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.mail.reply_contracts import (
    DEFAULT_REPLY_CONFIDENCE_THRESHOLD,
    REPLY_CONFIDENCE_THRESHOLD_KEY,
)
from app.outreach.settings import (
    SettingsValidationError,
    VersionConflictError,
    _rows_by_key,
    _write_row,
)

# Two decimals (0.70, 0.85) is as fine as an admin needs and keeps the audit trail readable.
THRESHOLD_STEP: Final = Decimal("0.01")
THRESHOLD_FIELD: Final = "confidence_threshold"
THRESHOLD_INVALID_MESSAGE: Final = "The threshold must be between 0 and 1 with at most 2 decimals."


@dataclass(frozen=True, slots=True)
class ConfidenceThresholdState:
    """The effective threshold and its row version (0 = still the code default)."""

    value: Decimal
    version: int


def _is_valid_threshold(value: Decimal) -> bool:
    """True for a finite number from 0 to 1 inclusive with at most two decimals."""
    return (
        value.is_finite()
        and Decimal(0) <= value <= Decimal(1)
        and value == value.quantize(THRESHOLD_STEP)
    )


def _usable_threshold(stored: object) -> Decimal | None:
    """The stored value when it parses to a valid threshold, else None (a bad edit is ignored)."""
    if isinstance(stored, bool) or not isinstance(stored, str | int | float):
        return None
    try:
        parsed = Decimal(str(stored))
    except InvalidOperation:
        return None
    return parsed if _is_valid_threshold(parsed) else None


def read_confidence_threshold_state(db: Session) -> ConfidenceThresholdState:
    """Return the effective threshold and its version (the settings screen needs both)."""
    row = _rows_by_key(db, [REPLY_CONFIDENCE_THRESHOLD_KEY]).get(REPLY_CONFIDENCE_THRESHOLD_KEY)
    if row is None:
        return ConfidenceThresholdState(DEFAULT_REPLY_CONFIDENCE_THRESHOLD, 0)
    usable = _usable_threshold(row.value)
    return ConfidenceThresholdState(
        usable if usable is not None else DEFAULT_REPLY_CONFIDENCE_THRESHOLD, row.version
    )


def read_confidence_threshold(db: Session) -> Decimal:
    """Return the confidence below which a reply becomes "unclear"."""
    return read_confidence_threshold_state(db).value


def write_confidence_threshold(
    db: Session,
    actor: User,
    value: Decimal,
    version: int,
    *,
    ip_address: str | None = None,
    commit: bool = True,
    audit: bool = True,
) -> ConfidenceThresholdState:
    """Save a new threshold (admin only, D-094) and audit it as settings.reply_updated.

    A value equal to the saved one writes and audits nothing. The audit summary holds the old and
    new threshold (a plain number) and the versions.

    Args:
        db: session; committed on a real change.
        actor: the user making the change.
        value: the new threshold, 0 to 1 inclusive, at most two decimals.
        version: the row version the admin loaded (0 when no row exists yet).
        ip_address: caller address for the audit row.

    Raises:
        PermissionDeniedError: the actor may not manage reply settings.
        SettingsValidationError: the value is out of range or has too many decimals.
        VersionConflictError: the threshold changed since the admin loaded it.
    """
    if not has_permission(actor, Permission.MANAGE_REPLY_SETTINGS):
        raise PermissionDeniedError
    if not _is_valid_threshold(value):
        raise SettingsValidationError(
            [THRESHOLD_INVALID_MESSAGE], {THRESHOLD_FIELD: THRESHOLD_INVALID_MESSAGE}
        )
    # Locked, so two admins saving at once cannot both pass the version check.
    row = _rows_by_key(db, [REPLY_CONFIDENCE_THRESHOLD_KEY], lock=True).get(
        REPLY_CONFIDENCE_THRESHOLD_KEY
    )
    usable = _usable_threshold(row.value) if row is not None else None
    state = ConfidenceThresholdState(
        usable if usable is not None else DEFAULT_REPLY_CONFIDENCE_THRESHOLD,
        row.version if row is not None else 0,
    )
    if state.version != version:
        raise VersionConflictError
    if value == state.value and row is not None:
        return state
    if row is None and value == DEFAULT_REPLY_CONFIDENCE_THRESHOLD:
        return state  # saving the default creates nothing worth a row
    new_version = _write_row(db, REPLY_CONFIDENCE_THRESHOLD_KEY, str(value), actor, row)
    db.flush()
    if audit:
        record(
            db,
            action=AuditAction.SETTINGS_REPLY_UPDATED,
            actor_user_id=actor.id,
            object_type="settings",
            object_id=REPLY_CONFIDENCE_THRESHOLD_KEY,
            summary={
                "old_threshold": str(state.value),
                "new_threshold": str(value),
                "old_version": state.version,
                "new_version": new_version,
            },
            ip_address=ip_address,
        )
    if commit:
        db.commit()
    return ConfidenceThresholdState(value, new_version)
