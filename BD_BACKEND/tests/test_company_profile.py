"""Tests for the signature's company details: the service and /content/company-profile (T-523).

Needed because these values go into every outgoing email: every role may read them, only an admin
may change them, each real change saves a version and one audit row that names the changed fields
but never the values, a stale save answers 409, and an unsafe stored value must never be used.
Real PostgreSQL; users are synthetic and sign in through a real session cookie.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.content.company_profile import (
    COMPANY_PROFILE_ID,
    DEFAULT_COMPANY_PROFILE,
    SETTING_KEYS,
    CompanyProfileConflictError,
    read_company_profile,
    update_company_profile,
)
from app.content.models import ConfigType, ConfigVersion
from app.content.versions import ConfigValidationError
from app.core import services
from app.core.models import Setting, User, UserRole
from app.core.permissions import PermissionDeniedError
from app.db import get_session
from app.main import app as real_app

URL = "/content/company-profile"
SECRET_TAGLINE = "confidential-tagline-wording"
VALID = {
    "website": "https://alphaleo.tech/",
    "linkedin_url": "https://www.linkedin.com/company/alphaleo/home/",
    "location": "Hyderabad, Telangana",
    "tagline": "",
    "logo_url": "https://alphaleo.tech/wp-content/uploads/2025/11/alphaleo-logo-transparent.png",
    "default_title": "",
}


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _audit_rows(db: Session) -> list[AuditLog]:
    """Every content_config.updated row about the company details, oldest first."""
    return list(
        db.scalars(
            select(AuditLog)
            .where(
                AuditLog.action == "content_config.updated",
                AuditLog.object_type == ConfigType.COMPANY_PROFILE.value,
            )
            .order_by(AuditLog.occurred_at)
        )
    )


def _versions(db: Session) -> list[ConfigVersion]:
    """The saved history of the company details, oldest first."""
    return list(
        db.scalars(
            select(ConfigVersion)
            .where(ConfigVersion.config_type == ConfigType.COMPANY_PROFILE)
            .order_by(ConfigVersion.version_number)
        )
    )


def test_defaults_are_used_until_an_admin_saves(db_session: Session) -> None:
    """With no rows the effective details are the code defaults, location included."""
    profile = read_company_profile(db_session)

    assert profile == DEFAULT_COMPANY_PROFILE
    assert profile.location == "Hyderabad, Telangana"
    assert profile.website == "https://alphaleo.tech/"
    assert (profile.tagline, profile.default_title) == ("", "")
    assert db_session.scalars(select(Setting).where(Setting.key.like("company.%"))).all() == []


def test_admin_save_writes_six_rows_two_versions_and_one_audit_row(db_session: Session) -> None:
    """The first save stores all six keys, keeps the old values as v1, adds v2, audits once."""
    admin = make_user(db_session, role=UserRole.ADMIN)

    state = update_company_profile(
        db_session, admin, {**VALID, "tagline": SECRET_TAGLINE}, expected_version=0
    )

    assert state.profile.tagline == SECRET_TAGLINE
    assert state.version == 2
    stored = db_session.scalars(select(Setting).where(Setting.key.like("company.%")))
    rows = {row.key: row.value for row in stored}
    assert set(rows) == set(SETTING_KEYS.values())
    assert rows["company.tagline"] == SECRET_TAGLINE
    versions = _versions(db_session)
    assert [v.version_number for v in versions] == [1, 2]
    assert versions[0].snapshot["tagline"] == "" and versions[0].created_by is None
    assert versions[1].snapshot["tagline"] == SECRET_TAGLINE and versions[1].created_by == admin.id
    audit = _audit_rows(db_session)
    assert len(audit) == 1
    assert audit[0].object_id == str(COMPANY_PROFILE_ID)
    assert audit[0].summary["changed_fields"] == ["tagline"]
    assert SECRET_TAGLINE not in str(audit[0].summary)


def test_second_save_bumps_the_version_and_the_row_version(db_session: Session) -> None:
    """A later change creates version 3 and bumps only the changed row's own version."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    titled = {**VALID, "default_title": "Head of Sales"}
    first = update_company_profile(db_session, admin, titled, expected_version=0)

    second = update_company_profile(
        db_session, admin, {**titled, "location": "Pune"}, first.version
    )

    assert second.version == first.version + 1
    row_versions = {
        row.key: row.version
        for row in db_session.scalars(select(Setting).where(Setting.key.like("company.%")))
    }
    assert row_versions["company.default_title"] == 1
    assert row_versions["company.location"] == 2


def test_save_that_changes_nothing_writes_and_audits_nothing(db_session: Session) -> None:
    """Submitting the values already in effect creates no version, no row and no audit event."""
    admin = make_user(db_session, role=UserRole.ADMIN)

    state = update_company_profile(db_session, admin, VALID, expected_version=0)

    assert state.version == 0
    assert _versions(db_session) == []
    assert _audit_rows(db_session) == []
    assert db_session.scalars(select(Setting).where(Setting.key.like("company.%"))).all() == []


def test_stale_version_is_a_conflict_and_saves_nothing(db_session: Session) -> None:
    """Saving with an old version number raises the conflict error and changes nothing."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    update_company_profile(db_session, admin, {**VALID, "location": "Pune"}, expected_version=0)

    with pytest.raises(CompanyProfileConflictError):
        update_company_profile(
            db_session, admin, {**VALID, "location": "Delhi"}, expected_version=0
        )

    assert read_company_profile(db_session).location == "Pune"


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.MANAGER])
def test_only_an_admin_may_save(db_session: Session, role: UserRole) -> None:
    """A rep or manager is refused by the service itself, not only by the route."""
    with pytest.raises(PermissionDeniedError):
        update_company_profile(db_session, make_user(db_session, role=role), VALID, 0)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("website", "http://alphaleo.tech/"),
        ("website", "javascript:alert(1)"),
        ("linkedin_url", "https://evil.example/company/alphaleo"),
        ("logo_url", "data:image/png;base64,AAAA"),
        ("logo_url", "https://alphaleo.tech/logo.svg"),
        ("location", "<script>x</script>"),
        ("tagline", "Say {rep_name}"),
        ("default_title", "a" * 200),
    ],
)
def test_invalid_values_are_rejected_without_saving(
    db_session: Session, field: str, value: str
) -> None:
    """An unsafe or malformed value raises a fixed-message error and nothing is saved."""
    admin = make_user(db_session, role=UserRole.ADMIN)

    with pytest.raises(ConfigValidationError) as error:
        update_company_profile(db_session, admin, {**VALID, field: value}, expected_version=0)

    assert value not in str(error.value)
    assert _versions(db_session) == []


def test_unsafe_stored_value_falls_back_to_the_default(db_session: Session) -> None:
    """A row edited directly to a javascript: address is ignored when the details are read."""
    db_session.add(Setting(key="company.website", value="javascript:alert(1)", version=1))
    db_session.add(Setting(key="company.tagline", value="Kept as saved", version=1))
    db_session.flush()

    profile = read_company_profile(db_session)

    assert profile.website == DEFAULT_COMPANY_PROFILE.website
    assert profile.tagline == "Kept as saved"


def test_cleared_value_stays_empty_instead_of_the_default(db_session: Session) -> None:
    """An admin may clear the logo: the stored empty text wins over the code default."""
    admin = make_user(db_session, role=UserRole.ADMIN)

    update_company_profile(db_session, admin, {**VALID, "logo_url": ""}, expected_version=0)

    assert read_company_profile(db_session).logo_url == ""


# --- Routes ---


def test_every_role_may_read_and_anonymous_may_not(db_session: Session, app: FastAPI) -> None:
    """GET works for rep, manager and admin (public company data); no session answers 401."""
    for role in UserRole:
        response = _client(db_session, app, make_user(db_session, role=role)).get(URL)
        assert response.status_code == 200
        assert response.json()["location"] == "Hyderabad, Telangana"
        assert response.json()["version"] == 0
    assert _client(db_session, app, None).get(URL).status_code == 401


def test_put_is_admin_only(db_session: Session, app: FastAPI) -> None:
    """PUT answers 403 for a rep, a manager and an anonymous caller (CSRF first); saves nothing."""
    body = {**VALID, "version": 0, "location": "Pune"}
    for role in (UserRole.REP, UserRole.MANAGER):
        client = _client(db_session, app, make_user(db_session, role=role))
        assert client.put(URL, json=body).status_code == 403
    assert _client(db_session, app, None).put(URL, json=body).status_code == 403
    assert _versions(db_session) == []
    assert read_company_profile(db_session).location == "Hyderabad, Telangana"


def test_admin_put_saves_and_returns_the_new_version(db_session: Session, app: FastAPI) -> None:
    """An admin PUT answers 200 with the saved values and version; a stale one answers 409."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    client = _client(db_session, app, admin)

    saved = client.put(URL, json={**VALID, "version": 0, "default_title": "Head of Sales"})
    stale = client.put(URL, json={**VALID, "version": 0, "default_title": "Other"})

    assert saved.status_code == 200
    assert saved.json()["default_title"] == "Head of Sales"
    assert saved.json()["version"] == 2
    assert stale.status_code == 409
    assert client.get(URL).json()["default_title"] == "Head of Sales"


def test_put_with_an_unsafe_value_answers_422_with_a_fixed_message(
    db_session: Session, app: FastAPI
) -> None:
    """A rejected value answers 422 and the message never repeats the submitted text."""
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))

    response = client.put(URL, json={**VALID, "version": 0, "website": "http://marker.example/"})

    assert response.status_code == 422
    assert "marker" not in response.text


def test_put_rejects_missing_and_unknown_fields(db_session: Session, app: FastAPI) -> None:
    """The body must hold all six fields plus the version, and nothing else (422)."""
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    incomplete = {key: value for key, value in VALID.items() if key != "tagline"}

    assert client.put(URL, json={**incomplete, "version": 0}).status_code == 422
    assert client.put(URL, json={**VALID, "version": 0, "extra": "x"}).status_code == 422
