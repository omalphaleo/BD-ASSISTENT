"""Tests of the global default time zone setting: service and /sending/default-timezone (M5-A3).

Needed because this zone decides when leads and reps with no zone of their own are emailed
(D-014): it must default to Asia/Kolkata without any saved row, an unusable stored value must
never break scheduling, only an admin may read or change it, saves are versioned and audited
without the zone text, and only real IANA names are accepted. Users are synthetic; no network.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_setting, make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError
from app.db import get_session
from app.main import app as real_app
from app.outreach import settings
from app.outreach.settings import SettingsValidationError, VersionConflictError

KEY = "sending.default_timezone"


def _admin(db: Session) -> User:
    """A synthetic admin user."""
    return make_user(db, role=UserRole.ADMIN)


def _audit_rows(db: Session) -> list[AuditLog]:
    """Audit rows of a sending-settings change."""
    return list(
        db.scalars(select(AuditLog).where(AuditLog.action == "settings.sending_limits_updated"))
    )


# --- Service ---


def test_default_is_kolkata_with_version_zero_when_nothing_is_saved(db_session: Session) -> None:
    """No row: the zone is Asia/Kolkata at version 0, for the admin view and the plain reader."""
    state = settings.get_default_timezone(db_session, _admin(db_session))
    assert (state.name, state.version) == ("Asia/Kolkata", 0)
    assert settings.read_default_timezone(db_session) == "Asia/Kolkata"


@pytest.mark.parametrize("stored", ["IST", "", "asia/kolkata", None, 5, ["Asia/Kolkata"]])
def test_an_unusable_stored_value_reads_as_the_default(db_session: Session, stored: object) -> None:
    """A junk stored value never breaks scheduling: the reader returns Asia/Kolkata."""
    make_setting(db_session, key=KEY, value=stored)
    assert settings.read_default_timezone(db_session) == "Asia/Kolkata"


def test_a_valid_zone_is_saved_versioned_and_audited_without_the_zone_text(
    db_session: Session,
) -> None:
    """Saving America/New_York bumps the version, is read back, and the audit keeps no zone text."""
    admin = _admin(db_session)
    state = settings.update_default_timezone(db_session, admin, "America/New_York", 0)
    assert (state.name, state.version) == ("America/New_York", 1)
    assert settings.read_default_timezone(db_session) == "America/New_York"
    (audit,) = _audit_rows(db_session)
    assert audit.summary["changes"] == [{"key": KEY, "old_version": 0, "new_version": 1}]
    assert "America" not in str(audit.summary)


def test_saving_the_current_zone_writes_and_audits_nothing(db_session: Session) -> None:
    """Saving Asia/Kolkata while it is already effective is a no-op: version stays 0, no audit."""
    state = settings.update_default_timezone(db_session, _admin(db_session), "Asia/Kolkata", 0)
    assert state.version == 0
    assert _audit_rows(db_session) == []


@pytest.mark.parametrize(
    "name", ["IST", "", "asia/kolkata", "Karnataka", " Asia/Kolkata", "A" * 100]
)
def test_only_exact_iana_names_are_accepted(db_session: Session, name: str) -> None:
    """Abbreviations, wrong case, padding and junk raise a validation error and save nothing."""
    with pytest.raises(SettingsValidationError):
        settings.update_default_timezone(db_session, _admin(db_session), name, 0)
    assert settings.read_default_timezone(db_session) == "Asia/Kolkata"


def test_a_stale_version_is_refused(db_session: Session) -> None:
    """Saving with an old version raises a conflict and keeps the saved zone."""
    admin = _admin(db_session)
    settings.update_default_timezone(db_session, admin, "America/New_York", 0)
    with pytest.raises(VersionConflictError):
        settings.update_default_timezone(db_session, admin, "Europe/London", 0)
    assert settings.read_default_timezone(db_session) == "America/New_York"


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.MANAGER])
def test_only_an_admin_may_change_the_zone(db_session: Session, role: UserRole) -> None:
    """A rep or manager may not write the zone: the service itself refuses (object-level)."""
    user = make_user(db_session, role=role)
    with pytest.raises(PermissionDeniedError):
        settings.update_default_timezone(db_session, user, "Asia/Kolkata", 0)


def test_rep_may_read_but_manager_may_not(db_session: Session) -> None:
    """T-547: the service lets a rep read the zone and refuses a manager."""
    rep = make_user(db_session, role=UserRole.REP)
    manager = make_user(db_session, role=UserRole.MANAGER)
    assert settings.get_default_timezone(db_session, rep).version == 0
    with pytest.raises(PermissionDeniedError):
        settings.get_default_timezone(db_session, manager)


# --- API ---


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(db: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(db, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def test_get_and_put_round_trip(db_session: Session, app: FastAPI) -> None:
    """GET shows the default at version 0; PUT saves a zone and the next GET returns it."""
    client = _client(db_session, app, _admin(db_session))
    assert client.get("/sending/default-timezone").json() == {
        "name": "Asia/Kolkata",
        "version": 0,
    }
    response = client.put("/sending/default-timezone", json={"name": "Europe/London", "version": 0})
    assert response.status_code == 200
    assert response.json() == {"name": "Europe/London", "version": 1}
    assert client.get("/sending/default-timezone").json()["name"] == "Europe/London"


def test_invalid_name_is_422_and_stale_version_is_409(db_session: Session, app: FastAPI) -> None:
    """A bad name answers 422 invalid_value without echoing it; a stale version answers 409."""
    client = _client(db_session, app, _admin(db_session))
    bad = client.put("/sending/default-timezone", json={"name": "Narnia/Cair", "version": 0})
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_value"
    assert "Narnia" not in bad.text
    assert (
        client.put(
            "/sending/default-timezone", json={"name": "Europe/London", "version": 0}
        ).status_code
        == 200
    )
    stale = client.put("/sending/default-timezone", json={"name": "Asia/Dubai", "version": 0})
    assert stale.status_code == 409
    assert stale.json()["code"] == "version_conflict"


def test_non_admins_get_403_and_anonymous_gets_401(db_session: Session, app: FastAPI) -> None:
    """Reps and managers cannot PUT, a manager cannot GET (a rep can, T-547); signed out is 401."""
    body = {"name": "Asia/Kolkata", "version": 0}
    for role in (UserRole.REP, UserRole.MANAGER):
        client = _client(db_session, app, make_user(db_session, role=role))
        expected_read = 200 if role is UserRole.REP else 403
        assert client.get("/sending/default-timezone").status_code == expected_read
        assert client.put("/sending/default-timezone", json=body).status_code == 403
    anonymous = _client(db_session, app, None)
    assert anonymous.get("/sending/default-timezone").status_code == 401
    # A signed-out PUT is stopped earlier by the CSRF check (403), so it never changes anything.
    assert anonymous.put("/sending/default-timezone", json=body).status_code in (401, 403)


def test_overlong_name_is_rejected_by_the_schema(db_session: Session, app: FastAPI) -> None:
    """A name over 64 characters is a 422 from request validation, before the service runs."""
    client = _client(db_session, app, _admin(db_session))
    response = client.put("/sending/default-timezone", json={"name": "A" * 65, "version": 0})
    assert response.status_code == 422
