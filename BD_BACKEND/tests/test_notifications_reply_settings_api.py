"""Tests for the M6-B5 admin reply-settings routes.

Needed because the HTTP contract must enforce admin access, expose the server-owned bounds and
timezone, and preserve the warning and optimistic-version error shapes.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session (as in test_notifications_api)."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """Return a CSRF-aware client authenticated as the supplied user."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        session.commit()
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def test_reply_settings_requires_admin(db_session: Session, app: FastAPI) -> None:
    """Non-admin users cannot read the admin settings route."""
    rep = make_user(db_session, role=UserRole.REP)
    assert _client(db_session, app, rep).get("/admin/reply-settings").status_code == 403


def test_reply_settings_get_returns_contract(db_session: Session, app: FastAPI) -> None:
    """Admins receive effective values, per-setting versions, bounds, and timezone."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    response = _client(db_session, app, admin).get("/admin/reply-settings")

    assert response.status_code == 200
    body = response.json()
    assert body["confidence_threshold"] == 0.7
    assert body["sla_business_hours_end"] == "17:00"
    assert body["sla_reminder_interval_minutes"] == 60
    assert body["versions"] == {
        "confidence_threshold": 0,
        "sla_business_hours_end": 0,
        "sla_reminder_interval_minutes": 0,
    }
    assert body["bounds"]["sla_business_hours_end"] == {"format": "HH:MM"}
    assert "sla_timezone" in body


def test_reply_settings_warning_requires_explicit_confirmation(
    db_session: Session, app: FastAPI
) -> None:
    """An unusual threshold returns a non-writing 409 warning contract."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    client = _client(db_session, app, admin)
    response = client.put(
        "/admin/reply-settings",
        json={
            "confidence_threshold": 0.49,
            "sla_business_hours_end": "17:00",
            "sla_reminder_interval_minutes": 60,
            "versions": {
                "confidence_threshold": 0,
                "sla_business_hours_end": 0,
                "sla_reminder_interval_minutes": 0,
            },
        },
    )

    assert response.status_code == 409
    assert response.json()["code"] == "warning_confirmation_required"
