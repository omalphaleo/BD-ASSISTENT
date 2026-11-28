"""Tests for the /opt-outs routes (M3-B1, D-066, D-067).

Needed so the routes' access rules and fixed answers cannot drift: everyone signed in may list
and add, only a manager or admin may remove (a rep gets 403), anonymous callers get 401, and
errors use fixed messages that never echo what was sent. The tests use the real app with the
test's rolled-back session. All data is synthetic.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.compliance import make_opt_out
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

BASE_URL = "/opt-outs"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, role: UserRole | None) -> TestClient:
    """A client signed in as a new user of the role (or anonymous when role is None)."""
    client = CsrfTestClient(app)
    if role is not None:
        user: User = make_user(session, role=role)
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def test_anonymous_callers_get_401(app: FastAPI, db_session: Session) -> None:
    """Without a session cookie nothing is allowed: 401, or 403 from the CSRF check on a POST."""
    client = _client(db_session, app, None)

    assert client.get(BASE_URL).status_code == 401
    add = client.post(BASE_URL, json={"email": "a@example.com"})
    remove = client.post(f"{BASE_URL}/{uuid.uuid4()}/remove", json={"reason": "x"})
    assert add.status_code in {401, 403}
    assert remove.status_code in {401, 403}


@pytest.mark.parametrize("role", list(UserRole))
def test_every_role_can_list_and_add(app: FastAPI, db_session: Session, role: UserRole) -> None:
    """Rep, manager and admin may list (200) and add (201)."""
    client = _client(db_session, app, role)

    assert client.get(BASE_URL).status_code == 200
    created = client.post(BASE_URL, json={"email": " New@Example.com ", "reason": "asked"})

    assert created.status_code == 201
    body = created.json()
    assert body["email"] == "new@example.com"
    assert body["source"] == "manual"
    assert body["is_active"] is True


def test_list_returns_the_page_shape_and_filters(app: FastAPI, db_session: Session) -> None:
    """The list answers items, total, limit and offset and honours the address filter."""
    make_opt_out(db_session, email_normalized="findme@acme.example")
    make_opt_out(db_session, email_normalized="skip@other.example")
    client = _client(db_session, app, UserRole.REP)

    body = client.get(BASE_URL, params={"search": "acme", "limit": 10}).json()

    assert body["total"] == 1
    assert body["limit"] == 10
    assert body["offset"] == 0
    assert [item["email"] for item in body["items"]] == ["findme@acme.example"]


def test_list_rejects_an_out_of_range_page_size(app: FastAPI, db_session: Session) -> None:
    """limit above the maximum is a 422 from validation."""
    client = _client(db_session, app, UserRole.REP)

    assert client.get(BASE_URL, params={"limit": 1000}).status_code == 422


def test_add_invalid_address_is_422_with_a_fixed_message(app: FastAPI, db_session: Session) -> None:
    """A badly shaped address answers the fixed message and does not echo it."""
    client = _client(db_session, app, UserRole.REP)

    response = client.post(BASE_URL, json={"email": "not-an-email"})

    assert response.status_code == 422
    assert response.json() == {"detail": "Enter a valid email address."}


def test_add_duplicate_is_409(app: FastAPI, db_session: Session) -> None:
    """Adding an address that is already opted out answers 409 with a fixed message."""
    make_opt_out(db_session, email_normalized="dup@example.com")
    client = _client(db_session, app, UserRole.REP)

    response = client.post(BASE_URL, json={"email": "DUP@example.com"})

    assert response.status_code == 409
    assert response.json() == {"detail": "This address is already opted out."}


def test_a_rep_cannot_remove(app: FastAPI, db_session: Session) -> None:
    """A rep gets 403 on remove and the opt-out stays active."""
    row = make_opt_out(db_session)
    client = _client(db_session, app, UserRole.REP)

    response = client.post(f"{BASE_URL}/{row.id}/remove", json={"reason": "nope"})

    assert response.status_code == 403
    assert row.removed_at is None


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_manager_and_admin_can_remove(app: FastAPI, db_session: Session, role: UserRole) -> None:
    """A manager or admin removes with a reason; the row comes back inactive with the reason."""
    row = make_opt_out(db_session)
    client = _client(db_session, app, role)

    response = client.post(f"{BASE_URL}/{row.id}/remove", json={"reason": "customer asked"})

    assert response.status_code == 200
    body = response.json()
    assert body["is_active"] is False
    assert body["removal_reason"] == "customer asked"


def test_remove_errors_use_fixed_messages(app: FastAPI, db_session: Session) -> None:
    """Missing id is 404, a blank reason is 422 and a second removal is 409."""
    row = make_opt_out(db_session)
    client = _client(db_session, app, UserRole.MANAGER)

    missing = client.post(f"{BASE_URL}/{uuid.uuid4()}/remove", json={"reason": "x"})
    blank = client.post(f"{BASE_URL}/{row.id}/remove", json={"reason": "   "})
    first = client.post(f"{BASE_URL}/{row.id}/remove", json={"reason": "ok"})
    again = client.post(f"{BASE_URL}/{row.id}/remove", json={"reason": "ok"})

    assert (missing.status_code, missing.json()) == (404, {"detail": "Opt-out not found"})
    assert (blank.status_code, blank.json()) == (422, {"detail": "A reason is required."})
    assert first.status_code == 200
    assert (again.status_code, again.json()) == (
        409,
        {"detail": "This opt-out was already removed."},
    )
