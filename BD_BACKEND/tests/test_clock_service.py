"""Tests of the persisted admin test clock service on a real PostgreSQL (M5-A2).

Needed because the clock rules protect real recipients: forward only, at most 365 days, refused
while real sending is on, atomic advance, audited only when something changes. Users are
synthetic; the compliance gate row is the one seeded by migration 0008.
"""

from datetime import UTC, timedelta

import pytest
from factories.core import make_user
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.compliance.models import ComplianceGateStatus
from app.core import clock, clock_service
from app.core.models import ClockOffset, User, UserRole
from app.core.permissions import PermissionDeniedError

DAY = 24 * 60 * 60


def _admin(db: Session) -> User:
    """A synthetic admin."""
    return make_user(db, role=UserRole.ADMIN)


def _audit_rows(db: Session) -> list[AuditLog]:
    """All clock audit rows written so far."""
    return list(
        db.scalars(select(AuditLog).where(AuditLog.action == AuditAction.CLOCK_OFFSET_CHANGED))
    )


def test_state_with_no_row_is_zero_and_unshifted(db_session: Session) -> None:
    """No saved row means offset 0, not shifted, changes allowed."""
    state = clock_service.get_state(db_session, _admin(db_session))
    assert (state.offset_seconds, state.shifted, state.changes_allowed) == (0, False, True)
    assert state.max_offset_days == 365


def test_advance_persists_updates_process_clock_and_audits(db_session: Session) -> None:
    """Advance 1 day: row saved, now() moves about a day, one audit row with before/after."""
    admin = _admin(db_session)
    state = clock_service.advance(db_session, admin, days=1)
    assert state.offset_seconds == DAY
    assert state.shifted is True
    assert db_session.scalars(select(ClockOffset)).one().offset_seconds == DAY
    assert timedelta(days=1) - timedelta(seconds=5) < clock.now() - clock.real_now()
    (audit,) = _audit_rows(db_session)
    assert audit.summary == {
        "kind": "advance",
        "previous_offset_seconds": 0,
        "new_offset_seconds": DAY,
    }


def test_advances_add_up(db_session: Session) -> None:
    """Two advances add up instead of overwriting each other."""
    admin = _admin(db_session)
    clock_service.advance(db_session, admin, days=1)
    state = clock_service.advance(db_session, admin, hours=12)
    assert state.offset_seconds == DAY + 12 * 3600


def test_set_and_reset(db_session: Session) -> None:
    """Set an absolute value, then reset to 0; each change is audited with its kind."""
    admin = _admin(db_session)
    assert clock_service.set_offset(db_session, admin, 3 * DAY).offset_seconds == 3 * DAY
    assert clock_service.reset(db_session, admin).offset_seconds == 0
    assert [row.summary["kind"] for row in _audit_rows(db_session)] == ["set", "reset"]
    assert clock.get_admin_offset() == timedelta(0)


@pytest.mark.parametrize("seconds", [-1, 365 * DAY + 1])
def test_set_out_of_range_is_refused_and_writes_nothing(db_session: Session, seconds: int) -> None:
    """Below 0 or above 365 days raises and leaves no row and no audit event."""
    with pytest.raises(clock_service.OffsetOutOfRangeError):
        clock_service.set_offset(db_session, _admin(db_session), seconds)
    assert db_session.scalars(select(ClockOffset)).all() == []
    assert _audit_rows(db_session) == []


def test_set_to_exactly_365_days_is_allowed(db_session: Session) -> None:
    """The upper bound itself is valid."""
    state = clock_service.set_offset(db_session, _admin(db_session), 365 * DAY)
    assert state.offset_seconds == 365 * DAY


def test_advance_past_the_cap_is_refused(db_session: Session) -> None:
    """An advance that would pass 365 days raises."""
    admin = _admin(db_session)
    clock_service.set_offset(db_session, admin, 364 * DAY)
    with pytest.raises(clock_service.OffsetOutOfRangeError):
        clock_service.advance(db_session, admin, days=2)


def test_advance_by_zero_is_invalid(db_session: Session) -> None:
    """An advance of nothing is not a positive amount."""
    with pytest.raises(clock_service.InvalidAdvanceError):
        clock_service.advance(db_session, _admin(db_session))


def test_no_op_writes_nothing(db_session: Session) -> None:
    """Resetting at 0 and setting the current value change nothing: no row, no audit."""
    admin = _admin(db_session)
    clock_service.reset(db_session, admin)
    clock_service.set_offset(db_session, admin, 0)
    assert db_session.scalars(select(ClockOffset)).all() == []
    assert _audit_rows(db_session) == []


def test_changes_are_refused_while_real_sending_is_on(db_session: Session) -> None:
    """With the gate on, set, advance and reset all raise and state says changes are not allowed."""
    admin = _admin(db_session)
    gate = db_session.scalars(select(ComplianceGateStatus)).one()
    gate.real_sending_enabled = True
    gate.enabled_at = clock.now()  # the table requires a timestamp when enabled
    db_session.flush()
    with pytest.raises(clock_service.RealSendingActiveError):
        clock_service.advance(db_session, admin, days=1)
    with pytest.raises(clock_service.RealSendingActiveError):
        clock_service.set_offset(db_session, admin, 0)
    with pytest.raises(clock_service.RealSendingActiveError):
        clock_service.reset(db_session, admin)
    assert clock_service.get_state(db_session, admin).changes_allowed is False
    assert _audit_rows(db_session) == []


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.MANAGER])
def test_non_admin_is_refused(db_session: Session, role: UserRole) -> None:
    """Service re-checks the capability: reps and managers cannot read or change the clock."""
    user = make_user(db_session, role=role)
    with pytest.raises(PermissionDeniedError):
        clock_service.get_state(db_session, user)
    with pytest.raises(PermissionDeniedError):
        clock_service.advance(db_session, user, days=1)


def test_audit_summary_has_only_numbers_and_kind(db_session: Session) -> None:
    """The audit summary holds no timestamps, addresses or text beyond the kind."""
    clock_service.advance(db_session, _admin(db_session), minutes=5)
    (audit,) = _audit_rows(db_session)
    assert set(audit.summary) == {"kind", "previous_offset_seconds", "new_offset_seconds"}


def test_real_time_is_utc_aware(db_session: Session) -> None:
    """The state's times are timezone-aware UTC."""
    state = clock_service.get_state(db_session, _admin(db_session))
    assert state.current_time.tzinfo == UTC
    assert state.real_time.tzinfo == UTC
