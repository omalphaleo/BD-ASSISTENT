"""Tests for GET /compliance/sending-mode (T-205).

Needed because the interface decides whether to show a "test mode" notice from this route: it must
answer for every signed-in role, say false by default (the seeded gate row) and true once real
sending is on, answer null rather than guess when the row is missing, expose nothing but that one
boolean, refuse anonymous callers and offer no way to change the setting or write an audit event.
Uses the real app with the test's rolled-back session; all data is synthetic.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.compliance import make_compliance_gate_status
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.compliance.models import ComplianceGateStatus
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import UserRole
from app.db import get_session
from app.main import app as real_app

URL = "/compliance/sending-mode"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, role: UserRole | None) -> TestClient:
    """A client signed in as a new user of the role (anonymous when role is None)."""
    client = CsrfTestClient(app)
    if role is not None:
        token, _ = services.create_session(session, make_user(session, role=role))
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.MANAGER, UserRole.ADMIN])
def test_every_signed_in_role_reads_test_mode_by_default(
    app: FastAPI, db_session: Session, role: UserRole
) -> None:
    """The seeded gate row has real sending off, so each role gets false (test mode)."""
    response = _client(db_session, app, role).get(URL)

    assert response.status_code == 200
    assert response.json() == {"real_sending_enabled": False}


def test_answers_true_once_real_sending_is_on(app: FastAPI, db_session: Session) -> None:
    """With the gate switched on the route answers true."""
    # The table requires a timestamp whenever the flag is on.
    make_compliance_gate_status(db_session, real_sending_enabled=True, enabled_at=now())

    body = _client(db_session, app, UserRole.REP).get(URL).json()

    assert body == {"real_sending_enabled": True}


def test_missing_gate_row_answers_null_not_a_guess(app: FastAPI, db_session: Session) -> None:
    """No gate row: the answer is null (unknown), never false or true."""
    db_session.execute(delete(ComplianceGateStatus))
    db_session.flush()

    body = _client(db_session, app, UserRole.ADMIN).get(URL).json()

    assert body == {"real_sending_enabled": None}


def test_anonymous_caller_is_refused(app: FastAPI, db_session: Session) -> None:
    """Without a session cookie the route answers 401 and reveals nothing."""
    response = _client(db_session, app, None).get(URL)

    assert response.status_code == 401
    assert "real_sending_enabled" not in response.text


def test_exposes_only_the_one_boolean(app: FastAPI, db_session: Session) -> None:
    """The body has exactly one key: no timestamps, no user ids, no other gate fields."""
    body = _client(db_session, app, UserRole.REP).get(URL).json()

    assert set(body) == {"real_sending_enabled"}


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_cannot_be_changed_through_this_route(
    app: FastAPI, db_session: Session, method: str
) -> None:
    """Every write method is refused with 405 and the gate stays off, even for an admin."""
    client = _client(db_session, app, UserRole.ADMIN)

    response = client.request(method.upper(), URL, json={"real_sending_enabled": True})

    assert response.status_code == 405
    gate = db_session.scalars(select(ComplianceGateStatus)).one()
    assert gate.real_sending_enabled is False


def test_reading_writes_no_audit_event(app: FastAPI, db_session: Session) -> None:
    """The route only reads, so the audit log gets no new row."""
    before = db_session.scalar(select(func.count()).select_from(AuditLog))

    _client(db_session, app, UserRole.REP).get(URL)

    assert db_session.scalar(select(func.count()).select_from(AuditLog)) == before
