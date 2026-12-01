"""Tests that the admin test clock never moves login sessions (M5-A2, plan decision 3).

Needed because advancing the clock a day would otherwise expire every session, including the
admin's. Sessions read session_now(), which ignores the admin offset but still honours the
automated-test offset (set_offset), as the older session tests rely on.
"""

from datetime import timedelta

from factories.core import make_user
from sqlalchemy.orm import Session

from app.core import clock, clock_service, services
from app.core.models import UserRole


def test_advancing_the_admin_clock_keeps_sessions_valid(db_session: Session) -> None:
    """A session created before a +1 day advance is still valid afterwards."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    token, _ = services.create_session(db_session, admin)
    clock_service.advance(db_session, admin, days=1)
    assert services.get_active_session(db_session, token) is not None


def test_session_time_ignores_admin_offset_but_not_test_offset() -> None:
    """session_now follows set_offset only; now follows both."""
    clock.set_admin_offset(timedelta(days=3))
    clock.set_offset(timedelta(hours=1))
    try:
        assert timedelta(hours=1) - timedelta(seconds=5) < clock.session_now() - clock.real_now()
        assert clock.session_now() - clock.real_now() < timedelta(hours=1, seconds=5)
        assert clock.now() - clock.real_now() > timedelta(days=3)
    finally:
        clock.reset_offset()
