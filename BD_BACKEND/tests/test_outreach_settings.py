"""Tests of the sending settings service on a real PostgreSQL (M5-A1).

Needed because these limits steer every send (D-083, D-081): defaults must apply without any
saved row, an unusable stored value must never switch a limit off, saves are versioned and
audited without recipient data, conflicting values need confirmation, and only an admin may
read or change them. Users are synthetic; no network is used.
"""

import pytest
from factories.core import make_setting, make_user
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.core.models import Setting, UserRole
from app.core.permissions import PermissionDeniedError
from app.outreach import settings
from app.outreach.settings import (
    LimitConflictError,
    SettingsValidationError,
    VersionConflictError,
)

DEFAULT_VALUES: dict[str, object] = {
    "mailbox_daily_cap": 30,
    "mailbox_hourly_cap": 8,
    "person_contact_limit": 3,
    "min_gap_business_days": 1,
    "company_daily_cap": 2,
    "cooling_off_days": 90,
    "window_start": "09:00",
    "window_end": "17:00",
    "sequence_day_gaps": "0,3,7",
}


def _admin(db: Session):
    """A synthetic admin user."""
    return make_user(db, role=UserRole.ADMIN)


def _save(db: Session, admin, versions=None, **changes):
    """Save the defaults plus the given changes, using the versions currently stored."""
    versions = versions or settings.get_limits(db, admin).versions
    return settings.update_limits(
        db, admin, {**DEFAULT_VALUES, **changes}, versions, confirm_conflicts=False
    )


def _audit_rows(db: Session, action: str) -> list[AuditLog]:
    """Audit rows of one action."""
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_defaults_apply_when_nothing_is_saved(db_session: Session) -> None:
    """No rows: every limit is its documented default and every version is 0."""
    state = settings.get_limits(db_session, _admin(db_session))
    assert state.limits == settings.SendingLimits(**DEFAULT_VALUES)
    assert set(state.versions.values()) == {0}
    assert settings.read_sending_limits(db_session) == state.limits


@pytest.mark.parametrize("stored", [True, "30", 0, 5000, 2.5, None, [1]])
def test_unusable_stored_value_falls_back_to_the_default(
    db_session: Session, stored: object
) -> None:
    """A bad stored daily cap (bool, text, out of range) is ignored, never trusted."""
    make_setting(db_session, key="sending.mailbox_daily_cap", value=stored)
    assert settings.read_sending_limits(db_session).mailbox_daily_cap == 30


def test_contradicting_stored_pair_falls_back_together(db_session: Session) -> None:
    """A stored hourly cap above the daily cap, or a window ending before it starts, is ignored."""
    make_setting(db_session, key="sending.mailbox_daily_cap", value=5)
    make_setting(db_session, key="sending.mailbox_hourly_cap", value=50)
    make_setting(db_session, key="sending.window_start", value="18:00")
    make_setting(db_session, key="sending.window_end", value="09:00")
    limits = settings.read_sending_limits(db_session)
    assert (limits.mailbox_daily_cap, limits.mailbox_hourly_cap) == (30, 8)
    assert (limits.window_start, limits.window_end) == ("09:00", "17:00")


def test_save_writes_only_changed_keys_and_bumps_versions(db_session: Session) -> None:
    """Raising the daily cap creates one row at version 1 and leaves the others untouched."""
    admin = _admin(db_session)
    state = _save(db_session, admin, mailbox_daily_cap=40)
    assert state.limits.mailbox_daily_cap == 40
    assert state.versions["mailbox_daily_cap"] == 1
    assert state.versions["mailbox_hourly_cap"] == 0
    rows = db_session.scalars(select(Setting).where(Setting.key.like("sending.%"))).all()
    assert [r.key for r in rows] == ["sending.mailbox_daily_cap"]
    state = _save(db_session, admin, mailbox_daily_cap=50)
    assert state.versions["mailbox_daily_cap"] == 2


def test_save_audits_key_names_and_versions_only(db_session: Session) -> None:
    """One audit row names the key and versions; the old save with no change writes none."""
    admin = _admin(db_session)
    _save(db_session, admin, mailbox_daily_cap=40)
    _save(db_session, admin, mailbox_daily_cap=40)  # unchanged: nothing written or audited
    rows = _audit_rows(db_session, "settings.sending_limits_updated")
    assert len(rows) == 1
    assert rows[0].summary == {
        "changes": [{"key": "sending.mailbox_daily_cap", "old_version": 0, "new_version": 1}],
        "confirmed_warnings": [],
    }


def test_cooling_off_uses_the_existing_key(db_session: Session) -> None:
    """Changing cooling-off writes the existing campaigns.cooling_off_days row."""
    admin = _admin(db_session)
    state = _save(db_session, admin, cooling_off_days=60)
    assert state.limits.cooling_off_days == 60
    row = db_session.scalars(
        select(Setting).where(Setting.key == "campaigns.cooling_off_days")
    ).one()
    assert (row.value, row.version) == (60, 1)


@pytest.mark.parametrize(
    "changes",
    [
        {"mailbox_daily_cap": 0},
        {"mailbox_daily_cap": 961},
        {"mailbox_hourly_cap": 0},
        {"person_contact_limit": 2},
        {"person_contact_limit": 5},
        {"min_gap_business_days": 0},
        {"min_gap_business_days": 8},
        {"company_daily_cap": 1},
        {"company_daily_cap": 6},
        {"cooling_off_days": 44},
        {"cooling_off_days": 121},
        {"window_start": "9:00"},
        {"window_end": "24:00"},
        {"mailbox_daily_cap": 5, "mailbox_hourly_cap": 6},
        {"window_start": "17:00", "window_end": "09:00"},
        {"window_start": "09:00", "window_end": "09:59"},
    ],
)
def test_out_of_range_or_contradicting_values_are_rejected(
    db_session: Session, changes: dict
) -> None:
    """Each bound and cross-field rule raises a validation error and saves nothing."""
    admin = _admin(db_session)
    with pytest.raises(SettingsValidationError):
        _save(db_session, admin, **changes)
    assert db_session.scalars(select(Setting).where(Setting.key.like("sending.%"))).first() is None


def test_boundary_values_are_accepted(db_session: Session) -> None:
    """Both ends of every range are valid (a one-hour window, hourly equal to daily)."""
    admin = _admin(db_session)
    low = _save(
        db_session,
        admin,
        mailbox_daily_cap=1,
        mailbox_hourly_cap=1,
        person_contact_limit=3,
        min_gap_business_days=1,
        company_daily_cap=2,
        cooling_off_days=45,
        window_start="09:00",
        window_end="10:00",
    )
    assert low.limits.cooling_off_days == 45
    high = {
        **DEFAULT_VALUES,
        "mailbox_daily_cap": 960,
        "mailbox_hourly_cap": 960,
        "person_contact_limit": 4,
        "min_gap_business_days": 7,
        "company_daily_cap": 5,
        "cooling_off_days": 120,
        "window_start": "09:00",
        "window_end": "10:00",
        "sequence_day_gaps": "0,7,7,7",  # 4 contacts per 30 days needs a 4-step schedule
    }
    # A 7-day minimum gap is later than the planned follow-ups, so it needs confirming (D-083).
    state = settings.update_limits(db_session, admin, high, low.versions, confirm_conflicts=True)
    assert state.limits.min_gap_business_days == 7
    assert state.limits.mailbox_daily_cap == 960


@pytest.mark.parametrize(
    ("changes", "warning"),
    [
        ({"mailbox_daily_cap": 100}, "hourly_cap_cannot_reach_daily_limit"),
        ({"min_gap_business_days": 2}, "min_gap_exceeds_follow_up_spacing"),
    ],
)
def test_conflicting_values_need_confirmation(
    db_session: Session, changes: dict, warning: str
) -> None:
    """A conflict raises with its warning code; confirming saves it and audits the code (D-083)."""
    admin = _admin(db_session)
    with pytest.raises(LimitConflictError) as raised:
        _save(db_session, admin, **changes)
    assert raised.value.warnings == [warning]
    versions = settings.get_limits(db_session, admin).versions
    settings.update_limits(
        db_session, admin, {**DEFAULT_VALUES, **changes}, versions, confirm_conflicts=True
    )
    audit = _audit_rows(db_session, "settings.sending_limits_updated")[-1]
    assert audit.summary["confirmed_warnings"] == [warning]


def test_an_unrelated_save_does_not_repeat_an_accepted_warning(db_session: Session) -> None:
    """After a confirmed conflict, changing another field saves without asking again."""
    admin = _admin(db_session)
    versions = settings.get_limits(db_session, admin).versions
    settings.update_limits(
        db_session,
        admin,
        {**DEFAULT_VALUES, "mailbox_daily_cap": 100},
        versions,
        confirm_conflicts=True,
    )
    state = settings.get_limits(db_session, admin)
    values = {**DEFAULT_VALUES, "mailbox_daily_cap": 100, "company_daily_cap": 3}
    saved = settings.update_limits(db_session, admin, values, state.versions)
    assert saved.limits.company_daily_cap == 3


def test_stale_versions_are_refused(db_session: Session) -> None:
    """Saving with versions older than the stored ones raises and changes nothing."""
    admin = _admin(db_session)
    stale = settings.get_limits(db_session, admin).versions
    _save(db_session, admin, mailbox_daily_cap=40)
    with pytest.raises(VersionConflictError):
        _save(db_session, admin, versions=stale, mailbox_daily_cap=45)
    assert settings.read_sending_limits(db_session).mailbox_daily_cap == 40


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.MANAGER])
def test_only_an_admin_may_read_or_change_limits(db_session: Session, role: UserRole) -> None:
    """Rep and manager cannot change limits or recipients; only a manager is refused the view.

    A rep may read the limits (T-547) but every write stays admin-only.
    """
    user = make_user(db_session, role=role)
    if role is UserRole.REP:
        settings.get_limits(db_session, user)  # read-only view is allowed for a rep
    else:
        with pytest.raises(PermissionDeniedError):
            settings.get_limits(db_session, user)
    with pytest.raises(PermissionDeniedError):
        settings.update_limits(db_session, user, DEFAULT_VALUES, {})
    with pytest.raises(PermissionDeniedError):
        settings.get_test_recipients(db_session, user)
    with pytest.raises(PermissionDeniedError):
        settings.update_test_recipients(db_session, user, [], 0)


def test_test_recipients_default_to_nobody(db_session: Session) -> None:
    """No row: the list is empty at version 0, so no address is allowed."""
    assert settings.read_test_recipients(db_session) == ()
    assert settings.get_test_recipients(db_session, _admin(db_session)).version == 0


def test_test_recipients_are_normalised_saved_and_audited_without_addresses(
    db_session: Session,
) -> None:
    """Addresses are trimmed and lowercased; the audit row has counts and versions only."""
    admin = _admin(db_session)
    state = settings.update_test_recipients(
        db_session, admin, ["  Test.One@Example.com ", "two@example.com"], 0
    )
    assert state.addresses == ("test.one@example.com", "two@example.com")
    assert settings.read_test_recipients(db_session) == state.addresses
    audit = _audit_rows(db_session, "test_recipients.updated")[0]
    assert audit.summary == {
        "count_before": 0,
        "count_after": 2,
        "old_version": 0,
        "new_version": 1,
    }
    assert "example.com" not in str(audit.summary)


def test_unchanged_test_recipient_list_writes_nothing(db_session: Session) -> None:
    """Re-saving the same list keeps the version and adds no audit row."""
    admin = _admin(db_session)
    settings.update_test_recipients(db_session, admin, ["a@example.com"], 0)
    state = settings.update_test_recipients(db_session, admin, ["A@example.com"], 1)
    assert state.version == 1
    assert len(_audit_rows(db_session, "test_recipients.updated")) == 1


@pytest.mark.parametrize(
    "addresses",
    [["not-an-address"], ["a@example.com", "A@example.com"], ["@example.com"], ["a b@example.com"]]
    + [[f"user{n}@example.com" for n in range(settings.MAX_TEST_RECIPIENTS + 1)]],
)
def test_bad_test_recipient_lists_are_rejected(db_session: Session, addresses: list[str]) -> None:
    """A malformed address, a duplicate or an over-long list raises a validation error."""
    with pytest.raises(SettingsValidationError):
        settings.update_test_recipients(db_session, _admin(db_session), addresses, 0)


def test_domains_are_not_accepted_as_recipients(db_session: Session) -> None:
    """Only exact addresses are valid: a bare domain or wildcard is rejected (decision 4)."""
    for entry in ("example.com", "@example.com", "*@example.com"):
        with pytest.raises(SettingsValidationError):
            settings.update_test_recipients(db_session, _admin(db_session), [entry], 0)


def test_stale_test_recipient_version_is_refused(db_session: Session) -> None:
    """Saving the list with an out-of-date version raises and keeps the saved list."""
    admin = _admin(db_session)
    settings.update_test_recipients(db_session, admin, ["a@example.com"], 0)
    with pytest.raises(VersionConflictError):
        settings.update_test_recipients(db_session, admin, ["b@example.com"], 0)
    assert settings.read_test_recipients(db_session) == ("a@example.com",)


def test_unusable_stored_recipient_list_means_nobody(db_session: Session) -> None:
    """A stored value that is not a list of text allows nobody rather than everybody."""
    make_setting(db_session, key=settings.TEST_RECIPIENTS_KEY, value={"a": 1})
    assert settings.read_test_recipients(db_session) == ()
