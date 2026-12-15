"""Read and update the three administrator-controlled reply settings.

Needed because the reply-settings API and panel must share validation, version checks, defaults,
and one atomic audit transaction without putting admin-write logic in the SLA worker module.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.mail.reply_settings import (
    ConfidenceThresholdState,
    read_confidence_threshold_state,
    write_confidence_threshold,
)
from app.notifications.sla import (
    MAX_SLA_INTERVAL_MINUTES,
    MIN_SLA_INTERVAL_MINUTES,
    SLA_CLOSE_KEY,
    SLA_INTERVAL_KEY,
    read_sla_settings,
)
from app.outreach.calendar import parse_window_time
from app.outreach.settings import (
    SettingsValidationError,
    VersionConflictError,
    _rows_by_key,
    _write_row,
    read_default_timezone,
)

CONFIDENCE_KEY: Final = "replies.confidence_threshold"
DEFAULT_CONFIDENCE: Final = Decimal("0.7")
WARNING_LOW_THRESHOLD: Final = Decimal("0.5")
WARNING_HIGH_THRESHOLD: Final = Decimal("0.9")
WARNING_LOW: Final = "confidence_threshold_low"
WARNING_HIGH: Final = "confidence_threshold_high"


class ReplySettingsWarningError(Exception):
    """A valid threshold needs explicit confirmation before it is saved."""

    def __init__(self, warnings: list[str]) -> None:
        super().__init__(", ".join(warnings))
        self.warnings = warnings


@dataclass(frozen=True, slots=True)
class ReplySettingsState:
    """Effective reply settings, versions, bounds, and the effective SLA timezone."""

    confidence_threshold: Decimal
    sla_business_hours_end: str
    sla_reminder_interval_minutes: int
    sla_timezone: str
    versions: dict[str, int]


def bounds_payload() -> dict[str, object]:
    """Return the server-owned input bounds used by the reply-settings panel."""
    return {
        "confidence_threshold": {"min": 0, "max": 1, "step": 0.01},
        "sla_business_hours_end": {"format": "HH:MM"},
        "sla_reminder_interval_minutes": {
            "min": MIN_SLA_INTERVAL_MINUTES,
            "max": MAX_SLA_INTERVAL_MINUTES,
            "step": 1,
        },
    }


def _parse_threshold(value: Decimal | float | int | str) -> Decimal:
    """Parse and validate the confidence threshold as a finite decimal."""
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise SettingsValidationError(
            ["The threshold must be between 0 and 1 with at most 2 decimals."],
            {"confidence_threshold": "The threshold is not valid."},
        ) from None
    if not parsed.is_finite() or parsed < 0 or parsed > 1 or parsed.as_tuple().exponent < -2:
        raise SettingsValidationError(
            ["The threshold must be between 0 and 1 with at most 2 decimals."],
            {"confidence_threshold": "The threshold is not valid."},
        )
    return parsed


def _parse_close(value: str) -> str:
    """Validate and normalize the local close-of-business time."""
    try:
        parsed = parse_window_time(value)
    except (TypeError, ValueError):
        raise SettingsValidationError(
            ["The SLA close time must use HH:MM in 24-hour time."],
            {"sla_business_hours_end": "The close time is not valid."},
        ) from None
    return parsed.strftime("%H:%M")


def _parse_interval(value: int) -> int:
    """Validate the whole-minute reminder interval."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise SettingsValidationError(
            ["The SLA reminder interval must be a whole number of minutes."],
            {"sla_reminder_interval_minutes": "The interval is not valid."},
        )
    if not MIN_SLA_INTERVAL_MINUTES <= value <= MAX_SLA_INTERVAL_MINUTES:
        raise SettingsValidationError(
            ["The SLA reminder interval must be between 60 and 1440 minutes."],
            {"sla_reminder_interval_minutes": "The interval is out of range."},
        )
    return value


def read_reply_settings(db: Session) -> ReplySettingsState:
    """Return effective reply settings, versions, bounds, and the SLA timezone."""
    rows = _rows_by_key(db, [CONFIDENCE_KEY, SLA_CLOSE_KEY, SLA_INTERVAL_KEY])
    confidence = read_confidence_threshold_state(db)
    sla = read_sla_settings(db)
    close = sla.close.strftime("%H:%M")
    interval = int(sla.interval.total_seconds() // 60)
    return ReplySettingsState(
        confidence_threshold=confidence.value,
        sla_business_hours_end=close,
        sla_reminder_interval_minutes=interval,
        sla_timezone=read_default_timezone(db),
        versions={
            CONFIDENCE_KEY: rows[CONFIDENCE_KEY].version if CONFIDENCE_KEY in rows else 0,
            SLA_CLOSE_KEY: rows[SLA_CLOSE_KEY].version if SLA_CLOSE_KEY in rows else 0,
            SLA_INTERVAL_KEY: rows[SLA_INTERVAL_KEY].version if SLA_INTERVAL_KEY in rows else 0,
        },
    )


def update_reply_settings(
    db: Session,
    actor: User,
    *,
    confidence_threshold: Decimal | float | int | str,
    sla_business_hours_end: str,
    sla_reminder_interval_minutes: int,
    versions: Mapping[str, int],
    confirm_warnings: bool = False,
    ip_address: str | None = None,
) -> ReplySettingsState:
    """Validate and atomically update reply settings.

    Raises:
        PermissionDeniedError: the actor is not an administrator.
        SettingsValidationError: a submitted value is invalid.
        VersionConflictError: a setting changed since the form was loaded.
        ReplySettingsWarningError: the threshold needs explicit confirmation.
    """
    if not has_permission(actor, Permission.MANAGE_REPLY_SETTINGS):
        raise PermissionDeniedError

    threshold = _parse_threshold(confidence_threshold)
    close = _parse_close(sla_business_hours_end)
    interval = _parse_interval(sla_reminder_interval_minutes)
    rows = _rows_by_key(db, [CONFIDENCE_KEY, SLA_CLOSE_KEY, SLA_INTERVAL_KEY], lock=True)
    current = read_reply_settings(db)
    expected = {
        CONFIDENCE_KEY: versions.get(CONFIDENCE_KEY),
        SLA_CLOSE_KEY: versions.get(SLA_CLOSE_KEY),
        SLA_INTERVAL_KEY: versions.get(SLA_INTERVAL_KEY),
    }
    if any(expected[key] != current.versions[key] for key in expected):
        raise VersionConflictError

    new_values: dict[str, object] = {
        CONFIDENCE_KEY: threshold,
        SLA_CLOSE_KEY: close,
        SLA_INTERVAL_KEY: interval,
    }
    current_values: dict[str, object] = {
        CONFIDENCE_KEY: current.confidence_threshold,
        SLA_CLOSE_KEY: current.sla_business_hours_end,
        SLA_INTERVAL_KEY: current.sla_reminder_interval_minutes,
    }
    changed = [key for key in new_values if new_values[key] != current_values[key]]
    if not changed:
        return current

    warnings: list[str] = []
    if threshold < WARNING_LOW_THRESHOLD:
        warnings.append(WARNING_LOW)
    if threshold > WARNING_HIGH_THRESHOLD:
        warnings.append(WARNING_HIGH)
    if warnings and not confirm_warnings:
        raise ReplySettingsWarningError(warnings)

    changes: list[dict[str, object]] = []
    if CONFIDENCE_KEY in changed:
        state: ConfidenceThresholdState = write_confidence_threshold(
            db,
            actor,
            threshold,
            current.versions[CONFIDENCE_KEY],
            ip_address=ip_address,
            commit=False,
            audit=False,
        )
        changes.append(
            {
                "key": CONFIDENCE_KEY,
                "old_value": str(current_values[CONFIDENCE_KEY]),
                "new_value": str(threshold),
                "old_version": current.versions[CONFIDENCE_KEY],
                "new_version": state.version,
            }
        )
    for key, value in ((SLA_CLOSE_KEY, close), (SLA_INTERVAL_KEY, interval)):
        if key not in changed:
            continue
        old_version = current.versions[key]
        new_version = _write_row(db, key, value, actor, rows.get(key))
        changes.append(
            {
                "key": key,
                "old_value": current_values[key],
                "new_value": value,
                "old_version": old_version,
                "new_version": new_version,
            }
        )

    db.flush()
    record(
        db,
        action=AuditAction.SETTINGS_REPLY_UPDATED,
        actor_user_id=actor.id,
        object_type="settings",
        object_id="reply_settings",
        summary={"changes": changes, "confirmed_warnings": warnings},
        ip_address=ip_address,
    )
    db.commit()
    return read_reply_settings(db)
