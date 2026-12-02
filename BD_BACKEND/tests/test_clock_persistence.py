"""Tests that the saved test clock reaches another process's copy of core.clock (M5-A2).

Needed because the API and the worker are separate processes: only the database row is shared,
so refresh_offset() must copy it into core.clock, and a missing row must clear the copy.
The "other process" is simulated by zeroing the in-memory copy before refreshing.
"""

from datetime import timedelta

from factories.core import make_user
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock, clock_service
from app.core.models import ClockOffset, UserRole


def test_refresh_copies_the_saved_offset_into_the_clock(db_session: Session) -> None:
    """A second process starts at 0, calls refresh_offset and now() moves by the saved offset."""
    clock_service.advance(db_session, make_user(db_session, role=UserRole.ADMIN), days=2)
    clock.set_admin_offset(timedelta(0))  # a fresh process knows nothing yet
    assert clock.now() - clock.real_now() < timedelta(seconds=5)
    assert clock_service.refresh_offset(db_session) == 2 * 24 * 3600
    assert clock.now() - clock.real_now() > timedelta(days=2) - timedelta(seconds=5)


def test_refresh_with_no_row_zeroes_the_copy(db_session: Session) -> None:
    """With no saved row a stale in-memory shift is cleared back to real time."""
    clock.set_admin_offset(timedelta(days=9))
    assert db_session.scalars(select(ClockOffset)).all() == []
    assert clock_service.refresh_offset(db_session) == 0
    assert clock.get_admin_offset() == timedelta(0)
