"""Single source of application time (UTC), with test offsets.

Needed so all code reads time from one place and time-dependent rules (scheduling,
timestamps) can be tested by shifting the clock. There are two independent shifts: the test
offset (set_offset/reset_offset, used by automated tests) and the admin offset (the persisted
test clock of M5-A2, copied from the database by core.clock_service.refresh_offset). now()
applies both; session_now() applies only the test offset, so advancing the admin clock never
expires or extends a login session. models.py uses now() for created_at/updated_at defaults.
"""

from datetime import UTC, datetime, timedelta

# Module-level state shared by the whole process; the test offset is non-zero only in tests.
_offset: timedelta = timedelta(0)
# Admin test-clock shift, mirrored from the clock_offsets row (never negative, M5-A2).
_admin_offset: timedelta = timedelta(0)


def real_now() -> datetime:
    """Return the real current UTC time with no shift at all (for showing the real time)."""
    # The only place in the codebase allowed to read the system clock.
    return datetime.now(UTC)


def now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime, shifted by both offsets."""
    return real_now() + _offset + _admin_offset


def session_now() -> datetime:
    """Return the time login sessions use: shifted by the test offset only.

    The admin test clock is a scheduling demo tool; letting it move session expiry would log
    everyone out whenever an admin advances a day (M5-A2).
    """
    return real_now() + _offset


def set_offset(delta: timedelta) -> None:
    """Shift every later now() call by delta (use a negative delta to go back in time)."""
    global _offset
    _offset = delta


def reset_offset() -> None:
    """Remove the test offset so now() returns real UTC again (the admin offset is separate)."""
    global _offset
    _offset = timedelta(0)


def set_admin_offset(delta: timedelta) -> None:
    """Set this process's copy of the persisted admin offset (called by clock_service)."""
    global _admin_offset
    _admin_offset = delta


def get_admin_offset() -> timedelta:
    """Return this process's current copy of the admin offset."""
    return _admin_offset
