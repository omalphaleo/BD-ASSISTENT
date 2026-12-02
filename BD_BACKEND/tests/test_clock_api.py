"""Tests of the /test-clock endpoints on a real PostgreSQL (M5-A2).

Needed because the routes are the only way an admin shifts the clock: every route is admin only
(reads too), errors use fixed codes the screen can tell apart, and a signed-out caller gets 401.
Users are synthetic and sign in through a real session cookie.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.compliance.models import ComplianceGateStatus
from app.config import get_settings
from app.core import clock, services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

DAY = 24 * 60 * 60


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


def _admin_client(db: Session, app: FastAPI) -> TestClient:
    """A client signed in as a new admin."""
    return _client(db, app, make_user(db, role=UserRole.ADMIN))


def test_get_returns_the_unshifted_state(db_session: Session, app: FastAPI) -> None:
    """With nothing saved the admin sees offset 0, not shifted, changes allowed."""
    response = _admin_client(db_session, app).get("/test-clock")
    assert response.status_code == 200
    body = response.json()
    assert (body["offset_seconds"], body["shifted"], body["changes_allowed"]) == (0, False, True)
    assert body["max_offset_days"] == 365


def test_advance_then_reset(db_session: Session, app: FastAPI) -> None:
    """Advance 1 day shows a shifted clock; reset returns it to 0."""
    client = _admin_client(db_session, app)
    advanced = client.post("/test-clock/advance", json={"days": 1})
    assert advanced.status_code == 200
    assert advanced.json()["offset_seconds"] == DAY
    assert advanced.json()["shifted"] is True
    reset = client.post("/test-clock/reset")
    assert reset.status_code == 200
    assert reset.json()["offset_seconds"] == 0


def test_put_sets_an_absolute_offset(db_session: Session, app: FastAPI) -> None:
    """PUT sets the offset to the given seconds."""
    response = _admin_client(db_session, app).put("/test-clock", json={"offset_seconds": 7200})
    assert response.status_code == 200
    assert response.json()["offset_seconds"] == 7200


@pytest.mark.parametrize("seconds", [-5, 366 * DAY])
def test_put_out_of_range_is_422_with_code(db_session: Session, app: FastAPI, seconds: int) -> None:
    """A negative or too large offset answers 422 offset_out_of_range."""
    response = _admin_client(db_session, app).put("/test-clock", json={"offset_seconds": seconds})
    assert response.status_code == 422
    assert response.json()["code"] == "offset_out_of_range"


def test_advance_by_nothing_is_422_invalid_advance(db_session: Session, app: FastAPI) -> None:
    """An advance of zero answers 422 invalid_advance."""
    response = _admin_client(db_session, app).post("/test-clock/advance", json={})
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_advance"


def test_negative_advance_is_rejected(db_session: Session, app: FastAPI) -> None:
    """A negative amount fails validation (the clock never goes backwards)."""
    response = _admin_client(db_session, app).post("/test-clock/advance", json={"days": -1})
    assert response.status_code == 422


def test_changes_while_real_sending_is_on_are_409(db_session: Session, app: FastAPI) -> None:
    """With the gate on, a write answers 409 real_sending_active and GET says not allowed."""
    gate = db_session.scalars(select(ComplianceGateStatus)).one()
    gate.real_sending_enabled = True
    gate.enabled_at = clock.now()  # the table requires a timestamp when enabled
    db_session.flush()
    client = _admin_client(db_session, app)
    response = client.post("/test-clock/advance", json={"days": 1})
    assert response.status_code == 409
    assert response.json()["code"] == "real_sending_active"
    assert client.get("/test-clock").json()["changes_allowed"] is False


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.MANAGER])
def test_non_admins_get_403_everywhere(db_session: Session, app: FastAPI, role: UserRole) -> None:
    """Reps and managers cannot read or change the clock."""
    client = _client(db_session, app, make_user(db_session, role=role))
    assert client.get("/test-clock").status_code == 403
    assert client.put("/test-clock", json={"offset_seconds": 1}).status_code == 403
    assert client.post("/test-clock/advance", json={"days": 1}).status_code == 403
    assert client.post("/test-clock/reset").status_code == 403


def test_signed_out_gets_401(db_session: Session, app: FastAPI) -> None:
    """Without a session the clock routes answer 401."""
    assert _client(db_session, app, None).get("/test-clock").status_code == 401
