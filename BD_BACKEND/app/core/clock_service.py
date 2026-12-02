"""The persisted admin test clock: read, set, advance, reset and copy to this process (M5-A2).

Needed because core.clock keeps its shift in memory, so a change made in the API process would
never reach the worker. The offset lives in the one-row clock_offsets table; every process calls
refresh_offset() (the API through a route dependency, the worker at the start of a task) to
copy it into core.clock. Admin routes and, later, the scheduler tick depend on it.

Rules (decision record 0002, decision 2; M5-A2 plan): forward only and at most 365 days; every
change is refused while real sending is on; a real change writes one `clock.offset_changed`
audit event and a no-op or refused call writes none.

Dependency note: reading the real-sending flag means importing `app.compliance.models`, an
upward import from `core`. It is the one agreed exception (ARCHITECTURE.md) and is guarded by
tests/test_clock_imports.py: only that models module may be imported here.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.audit.services import AuditAction, record
from app.compliance.models import ComplianceGateStatus
from app.core import clock
from app.core.models import ClockOffset, User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.db import get_engine

MAX_OFFSET_DAYS = 365
MAX_OFFSET_SECONDS = MAX_OFFSET_DAYS * 24 * 60 * 60

KIND_SET = "set"
KIND_ADVANCE = "advance"
KIND_RESET = "reset"


class RealSendingActiveError(Exception):
    """Raised when the clock is changed while real sending is switched on."""


class OffsetOutOfRangeError(Exception):
    """Raised when the new offset would be below 0 or above 365 days."""


class InvalidAdvanceError(Exception):
    """Raised when an advance is not a positive amount of time."""


@dataclass(frozen=True)
class ClockState:
    """What the clock looks like right now, for the admin screen."""

    offset_seconds: int
    shifted: bool
    current_time: datetime
    real_time: datetime
    max_offset_days: int
    changes_allowed: bool


def _require(actor: User) -> None:
    """Re-check the capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor may not manage the test clock.
    """
    if not has_permission(actor, Permission.MANAGE_TEST_CLOCK):
        raise PermissionDeniedError


def _real_sending_enabled(db: Session) -> bool:
    """True when the compliance gate says real sending is on (a missing row means off)."""
    return bool(db.scalar(select(ComplianceGateStatus.real_sending_enabled).limit(1)))


def _stored_seconds(db: Session) -> int:
    """The saved offset in seconds; no row means 0."""
    return db.scalar(select(ClockOffset.offset_seconds).limit(1)) or 0


def refresh_offset(db: Session) -> int:
    """Copy the saved offset into this process's clock and return it in seconds.

    Called by the API (route dependency) and the worker so every process sees the same time.
    """
    seconds = _stored_seconds(db)
    clock.set_admin_offset(timedelta(seconds=seconds))
    return seconds


def refresh_offset_in_new_session() -> int:
    """Refresh from the database using a short-lived session (for worker tasks)."""
    with sessionmaker(bind=get_engine(), expire_on_commit=False)() as session:
        return refresh_offset(session)


def _state(db: Session, seconds: int) -> ClockState:
    """Build the response facts for an offset already loaded."""
    return ClockState(
        offset_seconds=seconds,
        shifted=seconds != 0,
        current_time=clock.now(),
        real_time=clock.real_now(),
        max_offset_days=MAX_OFFSET_DAYS,
        changes_allowed=not _real_sending_enabled(db),
    )


def get_state(db: Session, actor: User) -> ClockState:
    """Return the clock state (admin only), refreshing this process first.

    Raises:
        PermissionDeniedError: the actor may not manage the test clock.
    """
    _require(actor)
    return _state(db, refresh_offset(db))


def _locked_seconds(db: Session, *, will_write: bool) -> int:
    """Lock the single row and return its seconds, creating it only if a write needs it."""
    row = db.scalar(select(ClockOffset).with_for_update().limit(1))
    if row is None and will_write:
        # ON CONFLICT covers two admins creating the first row at once (unique singleton).
        db.execute(
            pg_insert(ClockOffset)
            .values(singleton=True, offset_seconds=0, updated_at=clock.now())
            .on_conflict_do_nothing(index_elements=["singleton"])
        )
        row = db.scalar(select(ClockOffset).with_for_update().limit(1))
    return row.offset_seconds if row else 0


def _change(
    db: Session,
    actor: User,
    kind: str,
    compute: Callable[[int], int],
    ip_address: str | None,
) -> ClockState:
    """Shared path of set, advance and reset.

    Raises:
        PermissionDeniedError: the actor may not manage the test clock.
        RealSendingActiveError: real sending is on (D-081, decision record 0002).
        OffsetOutOfRangeError: the result is below 0 or above 365 days.
        InvalidAdvanceError: raised by `compute` for a non-positive advance.
    """
    _require(actor)
    # Start from the saved time, so timestamps written below use the same clock as other processes.
    refresh_offset(db)
    if _real_sending_enabled(db):
        raise RealSendingActiveError
    # Lock first so two simultaneous advances add up instead of overwriting each other.
    previous = _locked_seconds(db, will_write=False)
    new = compute(previous)
    if not 0 <= new <= MAX_OFFSET_SECONDS:
        raise OffsetOutOfRangeError
    if new == previous:
        # Nothing changes, so nothing is written or audited (the row lock ends with the request).
        return _state(db, refresh_offset(db))
    _locked_seconds(db, will_write=True)
    row = db.scalars(select(ClockOffset).limit(1)).one()
    row.offset_seconds = new
    row.updated_at = clock.now()
    row.updated_by = actor.id
    db.flush()
    record(
        db,
        action=AuditAction.CLOCK_OFFSET_CHANGED,
        actor_user_id=actor.id,
        object_type="clock_offset",
        object_id=str(row.id),
        summary={"kind": kind, "previous_offset_seconds": previous, "new_offset_seconds": new},
        ip_address=ip_address,
    )
    db.commit()
    return _state(db, refresh_offset(db))


def set_offset(
    db: Session, actor: User, offset_seconds: int, *, ip_address: str | None = None
) -> ClockState:
    """Set the offset to an absolute number of seconds (0 to 365 days), admin only.

    Raises:
        PermissionDeniedError, RealSendingActiveError, OffsetOutOfRangeError: see `_change`.
    """
    return _change(db, actor, KIND_SET, lambda _previous: offset_seconds, ip_address)


def advance(
    db: Session,
    actor: User,
    *,
    days: int = 0,
    hours: int = 0,
    minutes: int = 0,
    ip_address: str | None = None,
) -> ClockState:
    """Move the clock forward by the given amount (must be positive), admin only.

    Raises:
        PermissionDeniedError, RealSendingActiveError, OffsetOutOfRangeError: see `_change`.
        InvalidAdvanceError: the amount is zero or negative.
    """
    delta = int(timedelta(days=days, hours=hours, minutes=minutes).total_seconds())

    def compute(previous: int) -> int:
        if delta <= 0:
            raise InvalidAdvanceError
        return previous + delta

    return _change(db, actor, KIND_ADVANCE, compute, ip_address)


def reset(db: Session, actor: User, *, ip_address: str | None = None) -> ClockState:
    """Put the clock back to real time (offset 0), admin only.

    Raises:
        PermissionDeniedError, RealSendingActiveError: see `_change`.
    """
    return _change(db, actor, KIND_RESET, lambda _previous: 0, ip_address)
