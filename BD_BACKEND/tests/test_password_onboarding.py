"""Tests for the A7 Step 2 password flow: temp-password generator, login expiry, guard, change.

Needed because the forced first-login reset is a security control: the server, not the
frontend, must block every data route until the temporary password is replaced, an expired one
must not sign anyone in, and the new password must be audited without ever being stored in clear.
They drive the real app.main.app with synthetic users; no real credentials are involved.
"""

import re
from collections.abc import Iterator
from datetime import timedelta

import pytest
from csrf_client import CsrfTestClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.config import get_settings
from app.core import services
from app.core.clock import now, set_offset
from app.core.models import User, UserRole, UserSession
from app.core.passwords import (
    TEMP_PASSWORD_LENGTH,
    TEMP_PASSWORD_LIFETIME_HOURS,
    generate_temp_password,
    hash_password,
    verify_password,
)
from app.core.permissions import PASSWORD_CHANGE_REQUIRED_DETAIL, PERMISSION_DENIED_DETAIL
from app.db import get_session
from app.main import app as real_app

TEMP_PASSWORD = "Temp-Pass-123456"
NEW_PASSWORD = "my-own-new-password-1"
EXPIRED_DETAIL_FRAGMENT = "temporary password has expired"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back database session."""

    def override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = override
    yield real_app
    real_app.dependency_overrides.clear()


def _make_user(
    session: Session,
    *,
    pending: bool,
    role: UserRole = UserRole.REP,
    expires_in: timedelta | None = timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS),
) -> User:
    """Insert a synthetic user who knows TEMP_PASSWORD; `pending` marks a first-login reset."""
    user = User(
        email=f"{role.value}-{'pending' if pending else 'normal'}@example.com",
        password_hash=hash_password(TEMP_PASSWORD),
        role=role,
        must_change_password=pending,
        temp_password_expires_at=(now() + expires_in) if pending and expires_in else None,
    )
    session.add(user)
    session.flush()
    return user


def _signed_in_client(session: Session, app: FastAPI, user: User) -> tuple[TestClient, str]:
    """Return a client with a real session cookie for the user, and that raw token."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client, token


def _audit_rows(session: Session, action: AuditAction) -> list[AuditLog]:
    """Return the audit rows of one action, oldest first."""
    statement = select(AuditLog).where(AuditLog.action == action.value).order_by(AuditLog.id)
    return list(session.execute(statement).scalars())


def test_generated_password_has_length_all_classes_and_no_look_alikes() -> None:
    """Every generated password is 16 characters with upper, lower, digit and symbol only."""
    for _ in range(200):
        password = generate_temp_password()

        assert len(password) == TEMP_PASSWORD_LENGTH
        assert re.search(r"[A-Z]", password)
        assert re.search(r"[a-z]", password)
        assert re.search(r"[0-9]", password)
        assert re.search(r"[^A-Za-z0-9]", password)
        assert not set(password) & set("Il1O0o")


def test_generated_passwords_differ() -> None:
    """Two generated passwords are not equal (the output is random, not fixed)."""
    assert len({generate_temp_password() for _ in range(50)}) == 50


def test_pending_user_is_blocked_on_a_data_route_with_the_reset_code(
    app: FastAPI, db_session: Session
) -> None:
    """A user with a pending reset gets 403 PASSWORD_CHANGE_REQUIRED on a normal endpoint."""
    client, _ = _signed_in_client(db_session, app, _make_user(db_session, pending=True))

    response = client.get("/users/me")

    assert response.status_code == 403
    assert response.json() == {"detail": PASSWORD_CHANGE_REQUIRED_DETAIL}


def test_pending_admin_is_blocked_from_admin_routes_too(app: FastAPI, db_session: Session) -> None:
    """The reset block applies before the role check, even for an admin on an admin route."""
    admin = _make_user(db_session, pending=True, role=UserRole.ADMIN)
    client, _ = _signed_in_client(db_session, app, admin)

    response = client.get("/users")

    assert response.status_code == 403
    assert response.json() == {"detail": PASSWORD_CHANGE_REQUIRED_DETAIL}


def test_pending_user_can_still_reach_me_and_logout(app: FastAPI, db_session: Session) -> None:
    """The three exempt routes work while pending: /auth/me reports the flag, logout is 204."""
    client, _ = _signed_in_client(db_session, app, _make_user(db_session, pending=True))

    me = client.get("/auth/me")
    logout = client.post("/auth/logout")

    assert me.status_code == 200
    assert me.json()["must_change_password"] is True
    assert logout.status_code == 204


def test_normal_user_is_not_blocked_and_me_reports_false(app: FastAPI, db_session: Session) -> None:
    """A user without a pending reset reaches normal routes; the flag is false."""
    client, _ = _signed_in_client(db_session, app, _make_user(db_session, pending=False))

    assert client.get("/users/me").status_code == 200
    assert client.get("/auth/me").json()["must_change_password"] is False


def test_login_with_temporary_password_succeeds_and_reports_the_flag(
    app: FastAPI, db_session: Session
) -> None:
    """Login with a valid temporary password works and the response says a reset is pending."""
    user = _make_user(db_session, pending=True)

    response = CsrfTestClient(app).post(
        "/auth/login", json={"email": user.email, "password": TEMP_PASSWORD}
    )

    assert response.status_code == 200
    assert response.json()["must_change_password"] is True


def test_expired_temporary_password_gets_the_distinct_message(
    app: FastAPI, db_session: Session
) -> None:
    """Correct but expired (+49 h): 401 with the 'expired' message, no cookie, audited."""
    user = _make_user(db_session, pending=True)
    set_offset(timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS + 1))

    response = CsrfTestClient(app).post(
        "/auth/login", json={"email": user.email, "password": TEMP_PASSWORD}
    )

    assert response.status_code == 401
    assert EXPIRED_DETAIL_FRAGMENT in response.json()["detail"]
    assert get_settings().session_cookie_name not in response.cookies
    failed = _audit_rows(db_session, AuditAction.LOGIN_FAILED)
    assert failed[-1].summary["reason"] == "expired_temp_password"


def test_wrong_password_on_expired_account_stays_generic(app: FastAPI, db_session: Session) -> None:
    """A wrong password never gets the 'expired' message, so it cannot reveal the account state."""
    user = _make_user(db_session, pending=True)
    set_offset(timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS + 1))

    response = CsrfTestClient(app).post(
        "/auth/login", json={"email": user.email, "password": "definitely-not-it-1"}
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password"}


def test_change_password_ends_the_reset_and_unblocks_the_user(
    app: FastAPI, db_session: Session
) -> None:
    """Change with the right current password: 204, flag cleared, hash replaced, routes open."""
    user = _make_user(db_session, pending=True)
    client, _ = _signed_in_client(db_session, app, user)

    response = client.post(
        "/auth/change-password",
        json={"current_password": TEMP_PASSWORD, "new_password": NEW_PASSWORD},
    )

    assert response.status_code == 204
    db_session.refresh(user)
    assert user.must_change_password is False
    assert user.temp_password_expires_at is None
    assert verify_password(user.password_hash, NEW_PASSWORD)
    assert client.get("/users/me").status_code == 200  # same session, no longer blocked


def test_change_password_is_audited_without_any_password(app: FastAPI, db_session: Session) -> None:
    """One user.password_changed row, with no password text in its summary or anywhere in it."""
    user = _make_user(db_session, pending=True)
    client, _ = _signed_in_client(db_session, app, user)

    client.post(
        "/auth/change-password",
        json={"current_password": TEMP_PASSWORD, "new_password": NEW_PASSWORD},
    )

    rows = _audit_rows(db_session, AuditAction.USER_PASSWORD_CHANGED)
    assert len(rows) == 1
    assert rows[0].summary == {"was_temporary": True}
    assert TEMP_PASSWORD not in str(rows[0].summary)
    assert NEW_PASSWORD not in str(rows[0].summary)


def test_change_password_revokes_other_sessions_but_keeps_this_one(
    app: FastAPI, db_session: Session
) -> None:
    """Every other session of the user is revoked; the one that made the change stays active."""
    user = _make_user(db_session, pending=False)
    client, token = _signed_in_client(db_session, app, user)
    other_token, _ = services.create_session(db_session, user)

    response = client.post(
        "/auth/change-password",
        json={"current_password": TEMP_PASSWORD, "new_password": NEW_PASSWORD},
    )

    assert response.status_code == 204
    assert services.get_active_session(db_session, token) is not None
    assert services.get_active_session(db_session, other_token) is None
    revoked = db_session.execute(
        select(UserSession).where(
            UserSession.user_id == user.id, UserSession.revoked_at.isnot(None)
        )
    ).scalars()
    assert len(list(revoked)) == 1


def test_wrong_current_password_is_400_and_changes_nothing(
    app: FastAPI, db_session: Session
) -> None:
    """A wrong current password: 400 (not 401), the flag and the hash are unchanged."""
    user = _make_user(db_session, pending=True)
    client, _ = _signed_in_client(db_session, app, user)

    response = client.post(
        "/auth/change-password",
        json={"current_password": "wrong-password-123", "new_password": NEW_PASSWORD},
    )

    assert response.status_code == 400
    db_session.refresh(user)
    assert user.must_change_password is True
    assert verify_password(user.password_hash, TEMP_PASSWORD)
    assert _audit_rows(db_session, AuditAction.USER_PASSWORD_CHANGED) == []


def test_new_password_equal_to_current_is_400(app: FastAPI, db_session: Session) -> None:
    """Re-using the temporary password as the new one is refused (D8); the reset stays pending."""
    user = _make_user(db_session, pending=True)
    client, _ = _signed_in_client(db_session, app, user)

    response = client.post(
        "/auth/change-password",
        json={"current_password": TEMP_PASSWORD, "new_password": TEMP_PASSWORD},
    )

    assert response.status_code == 400
    db_session.refresh(user)
    assert user.must_change_password is True


@pytest.mark.parametrize("new_password", ["short-pw-1", "x" * 1025])
def test_new_password_length_is_enforced_by_the_schema(
    app: FastAPI, db_session: Session, new_password: str
) -> None:
    """Fewer than 12 or more than 1024 characters: 422, and the submitted value is not echoed."""
    client, _ = _signed_in_client(db_session, app, _make_user(db_session, pending=True))

    response = client.post(
        "/auth/change-password",
        json={"current_password": TEMP_PASSWORD, "new_password": new_password},
    )

    assert response.status_code == 422
    assert new_password not in response.text


def test_change_password_requires_sign_in(app: FastAPI) -> None:
    """Anonymous callers are refused (403 from the CSRF layer, which runs before sign-in checks)."""
    response = CsrfTestClient(app).post(
        "/auth/change-password",
        json={"current_password": TEMP_PASSWORD, "new_password": NEW_PASSWORD},
    )

    # Same as every anonymous POST in this API: no session means no CSRF token, so it is
    # refused before authentication is even evaluated; nothing is changed either way.
    assert response.status_code == 403


def test_permission_denied_still_uses_the_fixed_body_for_a_normal_user(
    app: FastAPI, db_session: Session
) -> None:
    """Without a pending reset a rep on an admin route still gets the ordinary fixed 403."""
    client, _ = _signed_in_client(db_session, app, _make_user(db_session, pending=False))

    response = client.get("/users")

    assert response.status_code == 403
    assert response.json() == {"detail": PERMISSION_DENIED_DETAIL}
