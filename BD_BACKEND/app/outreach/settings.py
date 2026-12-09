"""Typed sending settings: limits, sending window, test recipients and default zone (M5-A1, A3).

Needed because the planner, scheduler and send pipeline (M5-A4 to A7) must read one validated
set of limits (D-083), and the admin must change them safely: versioned, audited, with a warning
when values conflict. Rows live in the existing `settings` table, one per key; a missing row
means the code default (no seeding), and an unusable stored value is ignored in favour of the
default so a bad edit can never switch a limit off by accident. Everything else calls
read_sending_limits() / read_test_recipients() and never reads a raw key.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.setting_override import (
    DEFAULT_SEQUENCE_DAY_GAPS,
    InvalidSequenceDayGapsError,
    parse_sequence_day_gaps,
)
from app.core.models import Setting, User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.leads.engagement import COOLING_OFF_SETTING_KEY, read_cooling_off_days
from app.outreach.calendar import is_valid_zone_name

# Setting keys (m5.md section 6). The cooling-off key already exists and keeps its name.
TEST_RECIPIENTS_KEY: Final = "sending.test_recipients"
# Zone for leads and reps with none (M5-A3 decision 2): all leads and reps are in India today.
DEFAULT_TIMEZONE_KEY: Final = "sending.default_timezone"
DEFAULT_TIMEZONE: Final = "Asia/Kolkata"
WINDOW_FORMAT = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")  # 24-hour "HH:MM"
# Applied to an already lowercased address. Plain ASCII on purpose: it rejects wildcards such as
# "*@example.com" so the allow-list can only ever hold exact addresses (decision 4).
EMAIL_FORMAT = re.compile(r"^[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$")
MIN_WINDOW_MINUTES = 60  # a shorter window leaves no usable sending time (decision 8)
MAX_EMAIL_LENGTH = 320
MAX_TEST_RECIPIENTS = 100

# The fixed sequence is 3 emails with follow-ups at +3 and +7 calendar days (weekend rolled
# forward to Monday, D-082). A contact limit under 3 cannot fit it, and a Friday Step 1 send
# puts Step 2 on Monday (1 business day later), so a minimum gap above 1 business day delays it.
SEQUENCE_LENGTH = 3
MIN_FOLLOW_UP_BUSINESS_GAP = 1


@dataclass(frozen=True, slots=True)
class IntLimit:
    """One whole-number limit: its setting key, default and allowed range (both ends included)."""

    key: str
    default: int
    minimum: int
    maximum: int


# Field name (also the API field name) -> definition. Ranges are the approved bounds of the
# M5-A1 plan; the daily ceiling leaves room for BD's 800-1,000 target (D-029).
INT_LIMITS: Final[dict[str, IntLimit]] = {
    "mailbox_daily_cap": IntLimit("sending.mailbox_daily_cap", 30, 1, 2000),
    "mailbox_hourly_cap": IntLimit("sending.mailbox_hourly_cap", 8, 1, 200),
    "person_contact_limit": IntLimit("sending.person_contact_limit", 3, 1, 20),
    "min_gap_business_days": IntLimit("sending.min_gap_business_days", 1, 0, 10),
    "company_daily_cap": IntLimit("sending.company_daily_cap", 2, 1, 50),
    "cooling_off_days": IntLimit(COOLING_OFF_SETTING_KEY, 90, 1, 730),
}
DEFAULT_WINDOW_START: Final = "09:00"
DEFAULT_WINDOW_END: Final = "17:00"
# The follow-up cadence "0,3,7" (T-358): days to wait after the previous step.
SEQUENCE_DAY_GAPS_KEY: Final = "sending.sequence_day_gaps"
LIMIT_KEYS: Final[dict[str, str]] = {
    **{field: spec.key for field, spec in INT_LIMITS.items()},
    "window_start": "sending.window_start",
    "window_end": "sending.window_end",
    "sequence_day_gaps": SEQUENCE_DAY_GAPS_KEY,
}
LIMIT_FIELDS: Final = tuple(LIMIT_KEYS)

# Warning codes of a conflicting save (D-083); each applies when one of its fields changes.
WARNING_CONTACT_LIMIT = "contact_limit_below_sequence_length"
WARNING_MIN_GAP = "min_gap_exceeds_follow_up_spacing"
WARNING_FIELDS: Final = {
    WARNING_CONTACT_LIMIT: ("person_contact_limit",),
    WARNING_MIN_GAP: ("min_gap_business_days",),
}


class SettingsValidationError(Exception):
    """A submitted value breaks a rule. `problems` are fixed texts that never echo the input."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class VersionConflictError(Exception):
    """The settings changed since the admin loaded them; nothing was saved."""


class LimitConflictError(Exception):
    """The values conflict (D-083); saving needs explicit confirmation. Carries warning codes."""

    def __init__(self, warnings: list[str]) -> None:
        super().__init__(", ".join(warnings))
        self.warnings = warnings


@dataclass(frozen=True, slots=True)
class SendingLimits:
    """The effective sending limits. Window times are 24-hour "HH:MM" text (local time)."""

    mailbox_daily_cap: int
    mailbox_hourly_cap: int
    person_contact_limit: int
    min_gap_business_days: int
    company_daily_cap: int
    cooling_off_days: int
    window_start: str
    window_end: str
    # Days after the previous step, e.g. "0,3,7" = step 1 on day 0, step 2 on day 3, step 3 on
    # day 10. Last field with a default so older call sites keep working.
    sequence_day_gaps: str = DEFAULT_SEQUENCE_DAY_GAPS


@dataclass(frozen=True, slots=True)
class LimitsState:
    """Effective limits plus the version of each field's row (0 = still the code default)."""

    limits: SendingLimits
    versions: dict[str, int]


@dataclass(frozen=True, slots=True)
class TestRecipientsState:
    """The test-recipient allow-list (lowercase, sorted as saved) and its row version."""

    __test__ = False  # not a pytest class, despite the name

    addresses: tuple[str, ...]
    version: int


def _require(actor: User, permission: Permission) -> None:
    """Re-check a capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def _is_whole_number(value: object) -> bool:
    """True for an int that is not a bool (JSON true must not pass as 1)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _usable_int(value: object, spec: IntLimit) -> int | None:
    """The stored value when it is a whole number inside the allowed range, else None."""
    if _is_whole_number(value) and spec.minimum <= value <= spec.maximum:  # type: ignore[operator]
        return int(value)  # type: ignore[call-overload]
    return None


def _window_minutes(text: str) -> int:
    """Minutes after midnight of an already validated "HH:MM" text."""
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


def _rows_by_key(db: Session, keys: list[str], *, lock: bool = False) -> dict[str, Setting]:
    """Load the settings rows that exist for the keys, locked for update when about to change."""
    statement = select(Setting).where(Setting.key.in_(keys))
    if lock:
        statement = statement.with_for_update()
    return {row.key: row for row in db.scalars(statement)}


def _usable_gaps(row: Setting | None) -> str:
    """The stored cadence when it parses, else the default (a bad edit never breaks scheduling)."""
    stored = row.value if row is not None else None
    try:
        parse_sequence_day_gaps(stored)  # type: ignore[arg-type]
    except InvalidSequenceDayGapsError:
        return DEFAULT_SEQUENCE_DAY_GAPS
    return str(stored)


def _effective_limits(rows: Mapping[str, Setting], cooling_off_days: int) -> SendingLimits:
    """Apply the code default wherever a row is missing or holds an unusable value."""
    values: dict[str, object] = {}
    for field, spec in INT_LIMITS.items():
        row = rows.get(spec.key)
        usable = _usable_int(row.value, spec) if row is not None else None
        values[field] = spec.default if usable is None else usable
    values["cooling_off_days"] = cooling_off_days
    for field, default in (
        ("window_start", DEFAULT_WINDOW_START),
        ("window_end", DEFAULT_WINDOW_END),
    ):
        row = rows.get(LIMIT_KEYS[field])
        stored = row.value if row is not None else None
        values[field] = (
            stored if isinstance(stored, str) and WINDOW_FORMAT.match(stored) else default
        )
    values["sequence_day_gaps"] = _usable_gaps(rows.get(SEQUENCE_DAY_GAPS_KEY))
    # A stored pair that is individually valid but contradicts itself falls back as a pair.
    span = _window_minutes(str(values["window_end"])) - _window_minutes(str(values["window_start"]))
    if span < MIN_WINDOW_MINUTES:
        values["window_start"] = DEFAULT_WINDOW_START
        values["window_end"] = DEFAULT_WINDOW_END
    if values["mailbox_hourly_cap"] > values["mailbox_daily_cap"]:  # type: ignore[operator]
        values["mailbox_daily_cap"] = INT_LIMITS["mailbox_daily_cap"].default
        values["mailbox_hourly_cap"] = INT_LIMITS["mailbox_hourly_cap"].default
    return SendingLimits(**values)  # type: ignore[arg-type]


def read_sending_limits(db: Session) -> SendingLimits:
    """Return the effective sending limits (defaults where nothing was saved). No permission
    check: this is the entry point for the planner, scheduler and send pipeline (M5-A4 to A7).
    """
    return _limits_state(db).limits


def _limits_state(db: Session, rows: Mapping[str, Setting] | None = None) -> LimitsState:
    """Effective limits with the row versions (from the given rows, or freshly loaded)."""
    if rows is None:
        rows = _rows_by_key(db, list(LIMIT_KEYS.values()))
    limits = _effective_limits(rows, read_cooling_off_days(db))
    versions = {field: rows[key].version if key in rows else 0 for field, key in LIMIT_KEYS.items()}
    return LimitsState(limits=limits, versions=versions)


def get_limits(db: Session, actor: User) -> LimitsState:
    """Return the limits and their versions for the admin screen.

    Raises:
        PermissionDeniedError: the actor may not manage sending limits.
    """
    _require(actor, Permission.MANAGE_SENDING_LIMITS)
    return _limits_state(db)


def _validate(values: Mapping[str, object]) -> list[str]:
    """Problems with a complete set of submitted limits; fixed texts, never the input."""
    problems: list[str] = []
    for field, spec in INT_LIMITS.items():
        value = values[field]
        if _usable_int(value, spec) is None:
            problems.append(f"{field} must be a whole number from {spec.minimum} to {spec.maximum}")
    for field in ("window_start", "window_end"):
        value = values[field]
        if not (isinstance(value, str) and WINDOW_FORMAT.match(value)):
            problems.append(f"{field} must be a 24-hour time written HH:MM")
    try:
        parse_sequence_day_gaps(values["sequence_day_gaps"])  # type: ignore[arg-type]
    except InvalidSequenceDayGapsError as error:
        problems.append(str(error))
    if problems:
        return problems
    if values["mailbox_hourly_cap"] > values["mailbox_daily_cap"]:  # type: ignore[operator]
        problems.append("mailbox_hourly_cap must not be above mailbox_daily_cap")
    span = _window_minutes(str(values["window_end"])) - _window_minutes(str(values["window_start"]))
    if span < MIN_WINDOW_MINUTES:
        problems.append("the sending window must start before it ends and last at least 1 hour")
    return problems


def _conflict_warnings(values: Mapping[str, object], changed: set[str]) -> list[str]:
    """Warning codes for conflicting values, only for fields this save changes (D-083)."""
    warnings: list[str] = []
    if values["person_contact_limit"] < SEQUENCE_LENGTH:  # type: ignore[operator]
        warnings.append(WARNING_CONTACT_LIMIT)
    if values["min_gap_business_days"] > MIN_FOLLOW_UP_BUSINESS_GAP:  # type: ignore[operator]
        warnings.append(WARNING_MIN_GAP)
    return [w for w in warnings if changed.intersection(WARNING_FIELDS[w])]


def _write_row(db: Session, key: str, value: object, actor: User, existing: Setting | None) -> int:
    """Create or update one setting row and return its new version.

    Raises:
        VersionConflictError: another admin created the same row first.
    """
    if existing is not None:
        existing.value = value
        existing.version += 1
        existing.updated_by = actor.id
        return existing.version
    try:
        # A savepoint, so losing a race on the unique key does not poison the transaction.
        with db.begin_nested():
            db.add(Setting(key=key, value=value, version=1, updated_by=actor.id))
    except IntegrityError as error:
        raise VersionConflictError from error
    return 1


def update_limits(
    db: Session,
    actor: User,
    values: Mapping[str, object],
    versions: Mapping[str, int],
    *,
    confirm_conflicts: bool = False,
    ip_address: str | None = None,
) -> LimitsState:
    """Save a complete set of limits (admin only, D-083).

    Only values that differ from the current ones are written, each bumping its row version.
    A save that changes nothing writes and audits nothing. One audit event lists the changed
    keys with their old and new versions and any warnings the admin confirmed.

    Args:
        values: Every limit field with its new value.
        versions: The version of each field the admin saw when loading the screen.
        confirm_conflicts: True when the admin accepted the conflict warnings.

    Raises:
        PermissionDeniedError: the actor may not manage sending limits.
        SettingsValidationError: a value is out of range or the window/caps contradict.
        VersionConflictError: a row changed since the admin loaded it.
        LimitConflictError: the values conflict and `confirm_conflicts` is false.
    """
    _require(actor, Permission.MANAGE_SENDING_LIMITS)
    problems = _validate(values)
    if problems:
        raise SettingsValidationError(problems)
    rows = _rows_by_key(db, list(LIMIT_KEYS.values()), lock=True)
    state = _limits_state(db, rows)
    if any(versions.get(field) != current for field, current in state.versions.items()):
        raise VersionConflictError
    current_values = {field: getattr(state.limits, field) for field in LIMIT_FIELDS}
    changed = {field for field in LIMIT_FIELDS if values[field] != current_values[field]}
    if not changed:
        return state
    warnings = _conflict_warnings(values, changed)
    if warnings and not confirm_conflicts:
        raise LimitConflictError(warnings)

    changes = []
    for field in LIMIT_FIELDS:
        if field not in changed:
            continue
        key = LIMIT_KEYS[field]
        old_version = state.versions[field]
        new_version = _write_row(db, key, values[field], actor, rows.get(key))
        changes.append({"key": key, "old_version": old_version, "new_version": new_version})
    db.flush()
    record(
        db,
        action=AuditAction.SETTINGS_SENDING_LIMITS_UPDATED,
        actor_user_id=actor.id,
        object_type="settings",
        summary={"changes": changes, "confirmed_warnings": warnings},
        ip_address=ip_address,
    )
    db.commit()
    return _limits_state(db)


def normalise_addresses(addresses: list[str]) -> list[str]:
    """Trim and lowercase each address; reject a bad format, a duplicate or a too long list.

    Raises:
        SettingsValidationError: the list breaks a rule (messages never repeat an address).
    """
    cleaned = [address.strip().lower() for address in addresses]
    problems: list[str] = []
    if len(cleaned) > MAX_TEST_RECIPIENTS:
        problems.append(f"at most {MAX_TEST_RECIPIENTS} test recipients are allowed")
    if any(len(a) > MAX_EMAIL_LENGTH or not EMAIL_FORMAT.match(a) for a in cleaned):
        problems.append("every test recipient must be a valid email address")
    if len(set(cleaned)) != len(cleaned):
        problems.append("test recipients must not contain duplicates")
    if problems:
        raise SettingsValidationError(problems)
    return cleaned


def _recipients_state(row: Setting | None) -> TestRecipientsState:
    """The saved list, or an empty one (nobody allowed) when missing or unusable."""
    stored = row.value if row is not None else None
    if isinstance(stored, list) and all(isinstance(item, str) for item in stored):
        return TestRecipientsState(addresses=tuple(stored), version=row.version)  # type: ignore[union-attr]
    return TestRecipientsState(addresses=(), version=row.version if row is not None else 0)


def read_test_recipients(db: Session) -> tuple[str, ...]:
    """The addresses real-looking sends may go to until real sending is on (D-081). No permission
    check: the send path (M5-A6, A7) calls this. An empty tuple means nobody is allowed.
    """
    return _recipients_state(
        _rows_by_key(db, [TEST_RECIPIENTS_KEY]).get(TEST_RECIPIENTS_KEY)
    ).addresses


def get_test_recipients(db: Session, actor: User) -> TestRecipientsState:
    """Return the allow-list and its version (admin only).

    Raises:
        PermissionDeniedError: the actor may not manage sending limits.
    """
    _require(actor, Permission.MANAGE_SENDING_LIMITS)
    return _recipients_state(_rows_by_key(db, [TEST_RECIPIENTS_KEY]).get(TEST_RECIPIENTS_KEY))


def update_test_recipients(
    db: Session,
    actor: User,
    addresses: list[str],
    expected_version: int,
    *,
    ip_address: str | None = None,
) -> TestRecipientsState:
    """Replace the whole allow-list (admin only, D-081). Exact addresses only, no domains.

    The audit event holds counts and versions, never the addresses. A list equal to the saved
    one writes and audits nothing.

    Raises:
        PermissionDeniedError: the actor may not manage sending limits.
        SettingsValidationError: an address is malformed or duplicated.
        VersionConflictError: the list changed since the admin loaded it.
    """
    _require(actor, Permission.MANAGE_SENDING_LIMITS)
    cleaned = normalise_addresses(addresses)
    rows = _rows_by_key(db, [TEST_RECIPIENTS_KEY], lock=True)
    row = rows.get(TEST_RECIPIENTS_KEY)
    state = _recipients_state(row)
    if state.version != expected_version:
        raise VersionConflictError
    if list(state.addresses) == cleaned:
        return state
    new_version = _write_row(db, TEST_RECIPIENTS_KEY, cleaned, actor, row)
    db.flush()
    record(
        db,
        action=AuditAction.TEST_RECIPIENTS_UPDATED,
        actor_user_id=actor.id,
        object_type="settings",
        object_id=TEST_RECIPIENTS_KEY,
        summary={
            "count_before": len(state.addresses),
            "count_after": len(cleaned),
            "old_version": state.version,
            "new_version": new_version,
        },
        ip_address=ip_address,
    )
    db.commit()
    return TestRecipientsState(addresses=tuple(cleaned), version=new_version)


@dataclass(frozen=True, slots=True)
class DefaultTimezoneState:
    """The global default zone (an IANA name) and its row version (0 = still the code default)."""

    name: str
    version: int


def _timezone_state(row: Setting | None) -> DefaultTimezoneState:
    """The saved zone, or the code default when the row is missing or holds an unusable name."""
    stored = row.value if row is not None else None
    name = stored if isinstance(stored, str) and is_valid_zone_name(stored) else DEFAULT_TIMEZONE
    return DefaultTimezoneState(name=name, version=row.version if row is not None else 0)


def read_default_timezone(db: Session) -> str:
    """The IANA zone used for leads that have none (M5-A3 decision 2). No permission check: the
    planner and scheduler (M5-A4, A5) call this. An unusable stored value reads as the default,
    so a bad edit can never break scheduling.
    """
    row = _rows_by_key(db, [DEFAULT_TIMEZONE_KEY]).get(DEFAULT_TIMEZONE_KEY)
    return _timezone_state(row).name


def get_default_timezone(db: Session, actor: User) -> DefaultTimezoneState:
    """Return the default zone and its version (admin only).

    Raises:
        PermissionDeniedError: the actor may not manage sending limits.
    """
    _require(actor, Permission.MANAGE_SENDING_LIMITS)
    return _timezone_state(_rows_by_key(db, [DEFAULT_TIMEZONE_KEY]).get(DEFAULT_TIMEZONE_KEY))


def update_default_timezone(
    db: Session,
    actor: User,
    name: str,
    expected_version: int,
    *,
    ip_address: str | None = None,
) -> DefaultTimezoneState:
    """Save the global default zone (admin only). Only exact IANA names are accepted.

    A save equal to the current zone writes and audits nothing. The audit event holds the key
    and versions, never the zone text.

    Raises:
        PermissionDeniedError: the actor may not manage sending limits.
        SettingsValidationError: the name is not an installed IANA zone.
        VersionConflictError: the setting changed since the admin loaded it.
    """
    _require(actor, Permission.MANAGE_SENDING_LIMITS)
    if not is_valid_zone_name(name):
        raise SettingsValidationError(["default_timezone must be a valid IANA time zone name"])
    rows = _rows_by_key(db, [DEFAULT_TIMEZONE_KEY], lock=True)
    row = rows.get(DEFAULT_TIMEZONE_KEY)
    state = _timezone_state(row)
    if state.version != expected_version:
        raise VersionConflictError
    if state.name == name:
        return state
    new_version = _write_row(db, DEFAULT_TIMEZONE_KEY, name, actor, row)
    db.flush()
    record(
        db,
        action=AuditAction.SETTINGS_SENDING_LIMITS_UPDATED,
        actor_user_id=actor.id,
        object_type="settings",
        object_id=DEFAULT_TIMEZONE_KEY,
        summary={
            "changes": [
                {
                    "key": DEFAULT_TIMEZONE_KEY,
                    "old_version": state.version,
                    "new_version": new_version,
                }
            ],
            "confirmed_warnings": [],
        },
        ip_address=ip_address,
    )
    db.commit()
    return DefaultTimezoneState(name=name, version=new_version)
