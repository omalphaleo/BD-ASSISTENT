"""Tests for the M6-B5 reply-settings service and API contract.

Needed because the admin settings must validate all three values, protect every row with an
optimistic version, write atomically, and audit one combined change without exposing reply data.
"""

from decimal import Decimal

import pytest
from factories.core import make_user
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.core.models import UserRole
from app.mail.reply_settings import write_confidence_threshold
from app.notifications import reply_settings
from app.outreach.settings import VersionConflictError


def test_defaults_include_bounds_and_timezone(db_session: Session) -> None:
    """Missing rows return effective defaults, version zero, bounds, and timezone context."""
    state = reply_settings.read_reply_settings(db_session)

    assert state.confidence_threshold == Decimal("0.7")
    assert state.sla_business_hours_end == "17:00"
    assert state.sla_reminder_interval_minutes == 60
    assert state.versions == {
        reply_settings.CONFIDENCE_KEY: 0,
        reply_settings.SLA_CLOSE_KEY: 0,
        reply_settings.SLA_INTERVAL_KEY: 0,
    }
    assert reply_settings.bounds_payload()["sla_reminder_interval_minutes"]["max"] == 1440


def test_low_threshold_requires_confirmation(db_session: Session) -> None:
    """A threshold below 0.50 returns a warning and writes no settings."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    with pytest.raises(reply_settings.ReplySettingsWarningError) as error:
        reply_settings.update_reply_settings(
            db_session,
            admin,
            confidence_threshold=Decimal("0.49"),
            sla_business_hours_end="17:00",
            sla_reminder_interval_minutes=60,
            versions={
                reply_settings.CONFIDENCE_KEY: 0,
                reply_settings.SLA_CLOSE_KEY: 0,
                reply_settings.SLA_INTERVAL_KEY: 0,
            },
        )

    assert error.value.warnings == [reply_settings.WARNING_LOW]
    assert reply_settings.read_reply_settings(db_session).confidence_threshold == Decimal("0.7")


def test_confirmed_update_is_atomic_and_has_one_audit_row(db_session: Session) -> None:
    """A confirmed all-field update commits three rows and one combined audit event."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    state = reply_settings.update_reply_settings(
        db_session,
        admin,
        confidence_threshold=Decimal("0.8"),
        sla_business_hours_end="18:30",
        sla_reminder_interval_minutes=120,
        versions={
            reply_settings.CONFIDENCE_KEY: 0,
            reply_settings.SLA_CLOSE_KEY: 0,
            reply_settings.SLA_INTERVAL_KEY: 0,
        },
        confirm_warnings=True,
    )

    assert state.confidence_threshold == Decimal("0.8")
    assert state.sla_business_hours_end == "18:30"
    assert state.sla_reminder_interval_minutes == 120
    audits = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.action == AuditAction.SETTINGS_REPLY_UPDATED)
        )
    )
    assert len(audits) == 1
    assert {change["key"] for change in audits[0].summary["changes"]} == {
        reply_settings.CONFIDENCE_KEY,
        reply_settings.SLA_CLOSE_KEY,
        reply_settings.SLA_INTERVAL_KEY,
    }


def test_stale_any_setting_version_rejects_the_whole_update(db_session: Session) -> None:
    """A stale version prevents every setting in the combined update from changing."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    write_confidence_threshold(db_session, admin, Decimal("0.8"), 0)
    state = reply_settings.read_reply_settings(db_session)

    with pytest.raises(VersionConflictError):
        reply_settings.update_reply_settings(
            db_session,
            admin,
            confidence_threshold=Decimal("0.9"),
            sla_business_hours_end="18:00",
            sla_reminder_interval_minutes=120,
            versions={
                reply_settings.CONFIDENCE_KEY: 0,
                reply_settings.SLA_CLOSE_KEY: state.versions[reply_settings.SLA_CLOSE_KEY],
                reply_settings.SLA_INTERVAL_KEY: state.versions[reply_settings.SLA_INTERVAL_KEY],
            },
        )

    current = reply_settings.read_reply_settings(db_session)
    assert current.confidence_threshold == Decimal("0.8")
    assert current.sla_business_hours_end == "17:00"
