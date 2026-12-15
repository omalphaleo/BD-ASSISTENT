"""Tests for the reply confidence threshold settings: default, validation, permission, audit.

Needed because the threshold decides what the AI may automate (D-094) and only an admin may
change it, with versioning and an audit trail. Real PostgreSQL, synthetic users.
"""

from decimal import Decimal

import pytest
from factories.core import make_user
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.core.models import Setting, UserRole
from app.core.permissions import PermissionDeniedError
from app.mail.reply_contracts import REPLY_CONFIDENCE_THRESHOLD_KEY
from app.mail.reply_settings import (
    read_confidence_threshold,
    read_confidence_threshold_state,
    write_confidence_threshold,
)
from app.outreach.settings import SettingsValidationError, VersionConflictError


def _audits(db: Session) -> list[AuditLog]:
    """The reply-settings audit rows written so far."""
    return list(
        db.scalars(select(AuditLog).where(AuditLog.action == AuditAction.SETTINGS_REPLY_UPDATED))
    )


def test_default_is_point_seven_at_version_zero(db_session: Session) -> None:
    """With no row the threshold is 0.7 and the version is 0."""
    state = read_confidence_threshold_state(db_session)
    assert (state.value, state.version) == (Decimal("0.7"), 0)


def test_admin_raises_threshold_and_it_is_audited(db_session: Session) -> None:
    """Admin saves 0.8: version becomes 1, the read returns it, one audit row holds old and new."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    state = write_confidence_threshold(db_session, admin, Decimal("0.80"), 0)
    assert (state.value, state.version) == (Decimal("0.80"), 1)
    assert read_confidence_threshold(db_session) == Decimal("0.80")
    (audit,) = _audits(db_session)
    assert audit.summary["old_threshold"] == "0.7"
    assert audit.summary["new_threshold"] == "0.80"
    assert audit.object_id == REPLY_CONFIDENCE_THRESHOLD_KEY


def test_non_admin_is_refused_and_nothing_is_saved(db_session: Session) -> None:
    """A rep cannot change the threshold: PermissionDeniedError, no row, no audit."""
    rep = make_user(db_session, role=UserRole.REP)
    with pytest.raises(PermissionDeniedError):
        write_confidence_threshold(db_session, rep, Decimal("0.8"), 0)
    assert read_confidence_threshold_state(db_session).version == 0
    assert _audits(db_session) == []


@pytest.mark.parametrize("bad", ["-0.1", "1.01", "0.755", "NaN", "Infinity"])
def test_invalid_values_are_rejected(db_session: Session, bad: str) -> None:
    """Out of range, more than two decimals or non-finite values raise a validation error."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    with pytest.raises(SettingsValidationError):
        write_confidence_threshold(db_session, admin, Decimal(bad), 0)


@pytest.mark.parametrize("edge", ["0", "1", "0.00", "1.00"])
def test_range_endpoints_are_allowed(db_session: Session, edge: str) -> None:
    """0 and 1 are valid (the screen warns about them, the service allows them)."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    assert write_confidence_threshold(db_session, admin, Decimal(edge), 0).version == 1


def test_stale_version_conflicts(db_session: Session) -> None:
    """Saving with an old version raises VersionConflictError and changes nothing."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    write_confidence_threshold(db_session, admin, Decimal("0.8"), 0)
    with pytest.raises(VersionConflictError):
        write_confidence_threshold(db_session, admin, Decimal("0.9"), 0)
    assert read_confidence_threshold(db_session) == Decimal("0.80")


def test_unchanged_value_writes_and_audits_nothing(db_session: Session) -> None:
    """Saving the current value (or the default with no row) is a no-op."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    assert write_confidence_threshold(db_session, admin, Decimal("0.70"), 0).version == 0
    write_confidence_threshold(db_session, admin, Decimal("0.8"), 0)
    assert write_confidence_threshold(db_session, admin, Decimal("0.80"), 1).version == 1
    assert len(_audits(db_session)) == 1


@pytest.mark.parametrize("stored", ["abc", 5, True, None, "0.755"])
def test_unusable_stored_value_falls_back_to_default(db_session: Session, stored: object) -> None:
    """A hand-edited bad row never breaks triage: the default 0.7 applies, the version shows."""
    db_session.add(Setting(key=REPLY_CONFIDENCE_THRESHOLD_KEY, value=stored))
    db_session.flush()
    state = read_confidence_threshold_state(db_session)
    assert state.value == Decimal("0.7")
    assert state.version == 1
