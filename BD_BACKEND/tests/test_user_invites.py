"""Tests for A7 Step 3: create-and-invite, resend-invite, rename and the admin user list.

Needed because inviting a user is the one place a temporary password exists in clear: these
tests prove it is generated server-side, emailed (to the in-memory test sender), hashed, and
never stored, audited, logged or returned; that the whole action is atomic; that only admins
can do it; and that the existing admin safeguards still hold. They drive the real app.main.app
with synthetic users and mailboxes; the Graph sender does not exist yet, so a capturing fake
stands in for it.
"""

import ast
import logging
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from csrf_client import CsrfTestClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.config import get_settings
from app.core import services
from app.core.clock import now, set_offset
from app.core.models import User, UserRole
from app.core.passwords import (
    TEMP_PASSWORD_LIFETIME_HOURS,
    hash_password,
    verify_password,
)
from app.db import get_session
from app.mail import user_invites
from app.mail.invites import (
    INVITE_SUBJECT,
    PASSWORD_REDACTED,
    InviteEmail,
    InviteSendResult,
    MockInviteSender,
    get_invite_sender,
    render_invite,
)
from app.mail.models import SystemEmail
from app.main import app as real_app
from app.outreach.models import Mailbox

APP_DIR = Path(__file__).resolve().parent.parent / "app"
OLD_PASSWORD = "an-old-password-123"
ADMIN_MAILBOX = "admin-box@example.com"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back database session.

    Settings are pinned with no SYSTEM_SENDER_EMAIL so a developer's own .env cannot change the
    outcome; a test that needs the fallback sender calls _system_sender().
    """

    def override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = override
    _system_sender(real_app, None)
    yield real_app
    real_app.dependency_overrides.clear()


def _system_sender(app: FastAPI, address: str | None) -> None:
    """Make the app see the given SYSTEM_SENDER_EMAIL (None = unset) for this test."""
    settings = get_settings().model_copy(update={"system_sender_email": address})
    app.dependency_overrides[get_settings] = lambda: settings


class CapturingSender:
    """Stands in for the Graph sender (M7): keeps each InviteEmail, plain password included, in
    memory so a test can read what the user would have received, then stores the usual
    redacted copy through the mock. Nothing is transmitted.
    """

    def __init__(self, db: Session, sink: list[InviteEmail]) -> None:
        self._db = db
        self._sink = sink

    def send(self, email: InviteEmail) -> InviteSendResult:
        """Record the email in memory, then store the redacted copy."""
        self._sink.append(email)
        return MockInviteSender(self._db).send(email)


class FailingSender:
    """A sender whose delivery always fails, to prove the whole invite is rolled back."""

    def send(self, email: InviteEmail) -> InviteSendResult:
        """Fail like a Graph outage would."""
        raise RuntimeError("delivery failed")


@pytest.fixture
def emailed(monkeypatch: pytest.MonkeyPatch) -> list[InviteEmail]:
    """Replace the invite sender with the capturing fake; the list fills as invites are sent."""
    sink: list[InviteEmail] = []
    monkeypatch.setattr(user_invites, "get_invite_sender", lambda db: CapturingSender(db, sink))
    return sink


def _user(
    session: Session,
    role: UserRole,
    label: str,
    *,
    is_active: bool = True,
    pending: bool = False,
    expires_in: timedelta = timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS),
) -> User:
    """Insert a synthetic user who knows OLD_PASSWORD; `pending` makes them an unfinished invite."""
    user = User(
        email=f"{label}@example.com",
        name=label.title(),
        password_hash=hash_password(OLD_PASSWORD),
        role=role,
        is_active=is_active,
        must_change_password=pending,
        temp_password_expires_at=(now() + expires_in) if pending else None,
    )
    session.add(user)
    session.flush()
    return user


def _admin(session: Session, *, with_mailbox: bool = True) -> User:
    """An admin who owns (by default) one active mailbox, committed so a rolled-back invite
    cannot take the test's own setup rows with it.
    """
    admin = _user(session, UserRole.ADMIN, "admin")
    if with_mailbox:
        session.add(Mailbox(address=ADMIN_MAILBOX, owner_id=admin.id))
    session.commit()
    return admin


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """Return a client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _new_user_body(**overrides: object) -> dict[str, object]:
    """A valid create-user body; tests override only the field under test."""
    body: dict[str, object] = {"name": "New Rep", "email": "new.rep@example.com", "role": "rep"}
    body.update(overrides)
    return body


def _audit_rows(session: Session, action: AuditAction) -> list[AuditLog]:
    """The audit rows of one action, oldest first."""
    statement = select(AuditLog).where(AuditLog.action == action.value).order_by(AuditLog.id)
    return list(session.execute(statement).scalars())


def _count(session: Session, model: type) -> int:
    """How many rows a table holds."""
    return session.scalar(select(func.count()).select_from(model)) or 0


def _created(session: Session, response_json: dict[str, object]) -> User:
    """Reload the user a response describes."""
    return session.scalars(select(User).where(User.id == response_json["id"])).one()


# --- create and invite -------------------------------------------------------------------


def test_create_user_issues_a_temporary_password_and_pending_state(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """201: pending user, hashed temporary password, 48 h expiry, the admin as inviter."""
    admin = _admin(db_session)

    response = _client(db_session, app, admin).post(
        "/users", json=_new_user_body(email=" New.Rep@Example.com ")
    )

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "new.rep@example.com"
    assert body["name"] == "New Rep"
    assert body["status"] == "pending"
    assert body["must_change_password"] is True
    user = _created(db_session, body)
    assert user.invited_by_id == admin.id
    assert user.must_change_password is True
    expected_expiry = now() + timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS)
    assert abs((user.temp_password_expires_at - expected_expiry).total_seconds()) < 60
    assert len(emailed) == 1
    assert verify_password(user.password_hash, emailed[0].temporary_password)


def test_the_emailed_password_signs_in_and_forces_the_reset(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """Logging in with the emailed password works and reports a pending first-login reset."""
    admin = _admin(db_session)
    _client(db_session, app, admin).post("/users", json=_new_user_body())

    response = CsrfTestClient(app).post(
        "/auth/login",
        json={"email": "new.rep@example.com", "password": emailed[0].temporary_password},
    )

    assert response.status_code == 200
    assert response.json()["must_change_password"] is True


def test_temporary_password_is_never_stored_audited_logged_or_returned(
    app: FastAPI,
    db_session: Session,
    emailed: list[InviteEmail],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The plain password appears nowhere but the delivered email: not in any row, log or body."""
    caplog.set_level(logging.DEBUG)
    admin = _admin(db_session)

    response = _client(db_session, app, admin).post("/users", json=_new_user_body())

    password = emailed[0].temporary_password
    assert password not in response.text
    assert password not in caplog.text
    assert password not in repr(emailed[0])  # the dataclass keeps it out of repr
    for row in db_session.scalars(select(AuditLog)):
        assert password not in str(row.summary)
    for stored in db_session.scalars(select(SystemEmail)):
        assert password not in stored.body_text
        assert password not in stored.body_html
        assert password not in stored.subject
    created = db_session.scalars(select(User).where(User.email == "new.rep@example.com")).one()
    assert password not in created.password_hash


def test_stored_invite_is_from_the_admin_mailbox_with_the_login_link_and_no_password(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """system_emails keeps one invite: admin mailbox as sender, login URL, redacted password."""
    admin = _admin(db_session)

    _client(db_session, app, admin).post("/users", json=_new_user_body())

    stored = db_session.scalars(select(SystemEmail)).one()
    assert stored.from_address == ADMIN_MAILBOX
    assert stored.to_address == "new.rep@example.com"
    assert stored.subject == INVITE_SUBJECT
    assert stored.created_by_id == admin.id
    assert stored.mailbox_id is not None
    login_url = f"{get_settings().frontend_origin.rstrip('/')}/login"
    assert login_url in stored.body_text
    assert PASSWORD_REDACTED in stored.body_text
    assert "48 hours" in stored.body_text
    assert stored.internet_message_id.endswith("@example.com>")


def test_create_user_is_audited_without_the_password(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """One user.created row by the admin, with email, role and the invited flag only."""
    admin = _admin(db_session)

    _client(db_session, app, admin).post("/users", json=_new_user_body())

    row = _audit_rows(db_session, AuditAction.USER_CREATED)[-1]
    assert row.actor_user_id == admin.id
    assert row.summary == {"email": "new.rep@example.com", "role": "rep", "invited": True}


def test_create_with_no_mailbox_and_no_system_sender_is_409_and_creates_nothing(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """No admin mailbox and SYSTEM_SENDER_EMAIL unset: 409, and no user or email results."""
    admin = _admin(db_session, with_mailbox=False)
    before = _count(db_session, User)

    response = _client(db_session, app, admin).post("/users", json=_new_user_body())

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "you have no approved mailbox" in detail
    assert "SYSTEM_SENDER_EMAIL" not in detail  # no setting names in user-facing text (T-620)
    assert _count(db_session, User) == before
    assert _count(db_session, SystemEmail) == 0
    assert emailed == []


def test_create_without_an_admin_mailbox_falls_back_to_the_system_sender(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """T-470: no admin mailbox but SYSTEM_SENDER_EMAIL set: 201, sent from that address."""
    admin = _admin(db_session, with_mailbox=False)
    _system_sender(app, "no-reply@example.com")

    response = _client(db_session, app, admin).post("/users", json=_new_user_body())

    assert response.status_code == 201
    assert emailed[0].from_address == "no-reply@example.com"
    assert emailed[0].mailbox_id is None
    stored = db_session.scalars(select(SystemEmail)).one()
    assert stored.from_address == "no-reply@example.com"
    assert stored.mailbox_id is None


def test_the_admin_mailbox_wins_over_the_system_sender(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """With both an admin mailbox and a system sender, the admin's mailbox is the From."""
    admin = _admin(db_session)
    _system_sender(app, "no-reply@example.com")

    response = _client(db_session, app, admin).post("/users", json=_new_user_body())

    assert response.status_code == 201
    assert emailed[0].from_address == ADMIN_MAILBOX
    assert emailed[0].mailbox_id is not None


def test_an_inactive_admin_mailbox_does_not_count_as_a_sender(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """Only an ACTIVE owned mailbox can send the invite; otherwise the system sender is used."""
    admin = _admin(db_session, with_mailbox=False)
    db_session.add(Mailbox(address=ADMIN_MAILBOX, owner_id=admin.id, is_active=False))
    db_session.commit()
    client = _client(db_session, app, admin)

    assert client.post("/users", json=_new_user_body()).status_code == 409

    _system_sender(app, "no-reply@example.com")
    assert client.post("/users", json=_new_user_body()).status_code == 201
    assert emailed[0].from_address == "no-reply@example.com"


def test_a_new_user_starts_with_no_mailbox_and_no_mailbox_is_touched(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """T-470: creating a user links no mailbox and writes no mailbox audit row."""
    admin = _admin(db_session)
    free = Mailbox(address="free-box@example.com")
    db_session.add(free)
    db_session.commit()

    response = _client(db_session, app, admin).post("/users", json=_new_user_body())

    assert response.status_code == 201
    assert response.json()["mailboxes"] == []
    db_session.refresh(free)
    assert free.owner_id is None
    assert _audit_rows(db_session, AuditAction.MAILBOX_UPDATED) == []


def test_a_mailbox_id_in_the_create_body_is_refused(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """The create body no longer has a mailbox field: sending one is a 422 and creates nothing."""
    admin = _admin(db_session)
    before = _count(db_session, User)

    response = _client(db_session, app, admin).post(
        "/users", json=_new_user_body(mailbox_id="00000000-0000-4000-8000-000000000001")
    )

    assert response.status_code == 422
    assert _count(db_session, User) == before
    assert emailed == []


def test_duplicate_email_is_409_in_any_case_and_sends_nothing(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """An existing email, even in other letter case, is 409 with the 'already exists' message."""
    admin = _admin(db_session)
    _user(db_session, UserRole.REP, "taken")

    response = _client(db_session, app, admin).post(
        "/users", json=_new_user_body(email="TAKEN@example.com")
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "A user with this email already exists."}
    assert emailed == []
    assert _count(db_session, SystemEmail) == 0


def test_failed_delivery_rolls_the_whole_creation_back(
    app: FastAPI, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the sender fails, no user or audit row survives (atomic invite)."""
    admin = _admin(db_session)
    monkeypatch.setattr(user_invites, "get_invite_sender", lambda db: FailingSender())
    users_before = _count(db_session, User)
    created_audits_before = len(_audit_rows(db_session, AuditAction.USER_CREATED))

    client = _client(db_session, app, admin)
    with pytest.raises(RuntimeError):
        client.post("/users", json=_new_user_body())

    assert _count(db_session, User) == users_before
    assert len(_audit_rows(db_session, AuditAction.USER_CREATED)) == created_audits_before


@pytest.mark.parametrize(
    "body",
    [
        {"name": "A", "email": "no-at-sign", "role": "rep"},
        {"name": "A", "email": "a@example.com", "role": "superuser"},
        {"name": "A", "email": "a@example.com", "role": "manager"},  # removed role (T-600)
        {"email": "a@example.com", "role": "rep"},
        {"name": "   ", "email": "a@example.com", "role": "rep"},
        {"name": "A", "email": "a@example.com", "role": "rep", "password": "chosen-by-admin-1"},
    ],
    ids=[
        "no-at",
        "bad-role",
        "manager-role-removed",
        "no-name",
        "blank-name",
        "password-field-refused",
    ],
)
def test_create_user_invalid_body_is_422_without_echoing_values(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail], body: dict[str, object]
) -> None:
    """Invalid input is a 422 (an admin can no longer send a password at all) with no echo."""
    admin = _admin(db_session)

    response = _client(db_session, app, admin).post("/users", json=body)

    assert response.status_code == 422
    assert '"input"' not in response.text
    assert "chosen-by-admin-1" not in response.text


# --- resend invite / reset password --------------------------------------------------------


def test_resend_invite_for_a_pending_user_replaces_the_password_and_expiry(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """Resend: new emailed password works, the old one stops, expiry restarts, audited."""
    admin = _admin(db_session)
    pending = _user(
        db_session, UserRole.REP, "pending", pending=True, expires_in=timedelta(hours=1)
    )
    db_session.commit()

    response = _client(db_session, app, admin).post(f"/users/{pending.id}/resend-invite")

    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    db_session.refresh(pending)
    assert not verify_password(pending.password_hash, OLD_PASSWORD)
    assert verify_password(pending.password_hash, emailed[0].temporary_password)
    assert pending.temp_password_expires_at > now() + timedelta(hours=47)
    assert pending.invited_by_id == admin.id
    row = _audit_rows(db_session, AuditAction.USER_INVITE_RESENT)[-1]
    assert row.summary == {"was_pending": True}
    assert emailed[0].temporary_password not in str(row.summary)


def test_reset_password_for_an_active_user_forces_a_new_reset_and_ends_sessions(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """D11: an active user is re-flagged pending and every session of theirs is revoked."""
    admin = _admin(db_session)
    active = _user(db_session, UserRole.REP, "active")
    token, _ = services.create_session(db_session, active)

    response = _client(db_session, app, admin).post(f"/users/{active.id}/resend-invite")

    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    db_session.refresh(active)
    assert active.must_change_password is True
    assert services.get_active_session(db_session, token) is None
    assert _audit_rows(db_session, AuditAction.USER_INVITE_RESENT)[-1].summary == {
        "was_pending": False
    }


def test_resend_to_a_deactivated_user_is_409(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """A deactivated user must be reactivated first; nothing is sent."""
    admin = _admin(db_session)
    gone = _user(db_session, UserRole.REP, "gone", is_active=False)
    db_session.commit()

    response = _client(db_session, app, admin).post(f"/users/{gone.id}/resend-invite")

    assert response.status_code == 409
    assert emailed == []


def test_admin_cannot_reset_their_own_password_this_way(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """Self-targeting would lock the admin out of their own session: 409, nothing changes."""
    admin = _admin(db_session)

    response = _client(db_session, app, admin).post(f"/users/{admin.id}/resend-invite")

    assert response.status_code == 409
    db_session.refresh(admin)
    assert admin.must_change_password is False
    assert emailed == []


def test_resend_for_an_unknown_user_is_404(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """An id that matches no user is a 404."""
    admin = _admin(db_session)

    response = _client(db_session, app, admin).post(
        "/users/00000000-0000-4000-8000-000000000002/resend-invite"
    )

    assert response.status_code == 404


def test_resend_with_no_sender_is_409_and_the_system_sender_is_the_fallback(
    app: FastAPI, db_session: Session, emailed: list[InviteEmail]
) -> None:
    """The sender rule applies to re-invites: 409 and target untouched, then fallback works."""
    admin = _admin(db_session, with_mailbox=False)
    target = _user(db_session, UserRole.REP, "target")
    db_session.commit()
    client = _client(db_session, app, admin)

    response = client.post(f"/users/{target.id}/resend-invite")

    assert response.status_code == 409
    db_session.refresh(target)
    assert target.must_change_password is False

    _system_sender(app, "no-reply@example.com")
    assert client.post(f"/users/{target.id}/resend-invite").status_code == 200
    assert emailed[0].from_address == "no-reply@example.com"


def test_failed_delivery_rolls_a_resend_back(
    app: FastAPI, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the sender fails, the old password and sessions of the target stay as they were."""
    admin = _admin(db_session)
    target = _user(db_session, UserRole.REP, "target")
    token, _ = services.create_session(db_session, target)
    monkeypatch.setattr(user_invites, "get_invite_sender", lambda db: FailingSender())

    client = _client(db_session, app, admin)
    with pytest.raises(RuntimeError):
        client.post(f"/users/{target.id}/resend-invite")

    db_session.refresh(target)
    assert target.must_change_password is False
    assert verify_password(target.password_hash, OLD_PASSWORD)
    assert services.get_active_session(db_session, token) is not None


# --- rename ----------------------------------------------------------------------------------


def test_patch_name_updates_and_audits_without_the_name(app: FastAPI, db_session: Session) -> None:
    """PATCH name: 200, saved, one user.updated row naming the field (not the value)."""
    admin = _admin(db_session)
    rep = _user(db_session, UserRole.REP, "rep1")
    db_session.commit()

    response = _client(db_session, app, admin).patch(
        f"/users/{rep.id}", json={"name": "  Priya Shah "}
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Priya Shah"
    row = _audit_rows(db_session, AuditAction.USER_UPDATED)[-1]
    assert row.summary == {"fields": ["name"], "had_name": True}


def test_patch_same_name_writes_no_audit(app: FastAPI, db_session: Session) -> None:
    """Setting the name a user already has is a no-op."""
    admin = _admin(db_session)
    rep = _user(db_session, UserRole.REP, "rep1")
    db_session.commit()

    _client(db_session, app, admin).patch(f"/users/{rep.id}", json={"name": rep.name})

    assert _audit_rows(db_session, AuditAction.USER_UPDATED) == []


def test_patch_name_and_role_together(app: FastAPI, db_session: Session) -> None:
    """Both fields in one PATCH are applied, each with its own audit row."""
    admin = _admin(db_session)
    rep = _user(db_session, UserRole.REP, "rep1")
    db_session.commit()

    response = _client(db_session, app, admin).patch(
        f"/users/{rep.id}", json={"name": "New Name", "role": "admin"}
    )

    assert response.status_code == 200
    assert response.json()["name"] == "New Name"
    assert response.json()["role"] == "admin"
    assert len(_audit_rows(db_session, AuditAction.USER_UPDATED)) == 1
    assert len(_audit_rows(db_session, AuditAction.USER_ROLE_CHANGED)) == 1


def test_patch_with_nothing_to_change_is_422(app: FastAPI, db_session: Session) -> None:
    """An empty PATCH body is rejected instead of silently doing nothing."""
    admin = _admin(db_session)
    rep = _user(db_session, UserRole.REP, "rep1")
    db_session.commit()

    assert _client(db_session, app, admin).patch(f"/users/{rep.id}", json={}).status_code == 422


# --- list and status -------------------------------------------------------------------------


def test_list_shows_status_mailboxes_and_no_secrets(app: FastAPI, db_session: Session) -> None:
    """Each row carries the server-decided status and owned mailboxes; no hash, no password."""
    admin = _admin(db_session)
    _user(db_session, UserRole.REP, "a-active")
    _user(db_session, UserRole.REP, "b-pending", pending=True)
    _user(db_session, UserRole.REP, "c-expired", pending=True, expires_in=timedelta(hours=-1))
    _user(db_session, UserRole.REP, "d-inactive", is_active=False)
    db_session.commit()

    response = _client(db_session, app, admin).get("/users")

    assert response.status_code == 200
    rows = {row["email"]: row for row in response.json()}
    assert rows["a-active@example.com"]["status"] == "active"
    assert rows["b-pending@example.com"]["status"] == "pending"
    assert rows["c-expired@example.com"]["status"] == "expired"
    assert rows["d-inactive@example.com"]["status"] == "inactive"
    assert rows["admin@example.com"]["mailboxes"] == [ADMIN_MAILBOX]
    assert rows["a-active@example.com"]["mailboxes"] == []
    assert "password_hash" not in response.text
    emails = [row["email"] for row in response.json()]
    assert emails == sorted(emails)


def test_status_turns_expired_when_the_clock_passes_the_expiry(
    app: FastAPI, db_session: Session
) -> None:
    """A pending invite becomes 'expired' once the (test) clock passes its 48 h expiry."""
    admin = _admin(db_session)
    _user(db_session, UserRole.REP, "pending", pending=True)
    db_session.commit()
    assert _status_of(_client(db_session, app, admin), "pending@example.com") == "pending"

    set_offset(timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS + 1))

    # The offset also ages the admin's 12 h session, so sign in again after moving the clock.
    assert _status_of(_client(db_session, app, admin), "pending@example.com") == "expired"


def _status_of(client: TestClient, email: str) -> str:
    """The onboarding status the user list reports for one email."""
    return next(row["status"] for row in client.get("/users").json() if row["email"] == email)


# --- the invite email and the sender seam -----------------------------------------------------


def _invite(**overrides: object) -> InviteEmail:
    """A synthetic invite email for rendering tests."""
    values: dict[str, object] = {
        "mailbox_id": uuid.uuid4(),
        "from_address": ADMIN_MAILBOX,
        "to_address": "new.rep@example.com",
        "recipient_name": "New Rep",
        "admin_name": "Ada Admin",
        "login_url": "https://bd.example.com/login",
        "temporary_password": "Abc-123-secret-XYZ",
        "lifetime_hours": 48,
        "created_by_id": uuid.uuid4(),
    }
    values.update(overrides)
    return InviteEmail(**values)


def test_delivered_body_has_the_password_and_the_stored_body_does_not() -> None:
    """reveal_password=True includes it (HTML and text); False replaces it with the marker."""
    invite = _invite()

    delivered_html, delivered_text = render_invite(invite, reveal_password=True)
    stored_html, stored_text = render_invite(invite, reveal_password=False)

    assert "Abc-123-secret-XYZ" in delivered_html
    assert "Abc-123-secret-XYZ" in delivered_text
    assert "Abc-123-secret-XYZ" not in stored_html
    assert "Abc-123-secret-XYZ" not in stored_text
    assert PASSWORD_REDACTED in stored_text
    for body in (delivered_html, delivered_text):
        assert "Ada Admin" in body
        assert "https://bd.example.com/login" in body
        assert "new.rep@example.com" in body
        assert "48 hours" in body


def test_invite_html_escapes_user_supplied_values() -> None:
    """A name with markup cannot inject HTML into the email."""
    html_body, _ = render_invite(
        _invite(recipient_name="<script>alert(1)</script>", admin_name="<b>x</b>"),
        reveal_password=False,
    )

    assert "<script>" not in html_body
    assert "&lt;script&gt;" in html_body
    assert "<b>x</b>" not in html_body


def test_greeting_falls_back_to_the_address_without_a_name() -> None:
    """D3: a user without a name is greeted by their email address."""
    _, text_body = render_invite(_invite(recipient_name=None), reveal_password=False)

    assert text_body.startswith("Hi new.rep@example.com,")


def test_the_active_invite_sender_is_the_mock(db_session: Session) -> None:
    """Until M7 the invite sender is always the mock, which transmits nothing."""
    assert isinstance(get_invite_sender(db_session), MockInviteSender)


def test_mock_sender_accepts_the_system_sender_with_no_mailbox(db_session: Session) -> None:
    """An invite from the system sender address stores a row with no mailbox id."""
    admin = _admin(db_session)

    MockInviteSender(db_session).send(
        _invite(mailbox_id=None, from_address="no-reply@example.com", created_by_id=admin.id)
    )

    stored = db_session.scalars(select(SystemEmail)).one()
    assert stored.mailbox_id is None
    assert stored.from_address == "no-reply@example.com"


def test_mock_sender_stores_one_redacted_record_and_never_commits(db_session: Session) -> None:
    """The mock adds one system_emails row (flushed, not committed) with the password hidden."""
    admin = _admin(db_session)
    mailbox = db_session.scalars(select(Mailbox)).one()

    result = MockInviteSender(db_session).send(
        _invite(mailbox_id=mailbox.id, created_by_id=admin.id)
    )

    stored = db_session.scalars(select(SystemEmail)).one()
    assert stored.internet_message_id == result.message_id
    assert "Abc-123-secret-XYZ" not in stored.body_text
    assert db_session.in_transaction()


# --- layering ----------------------------------------------------------------------------------


def test_core_never_imports_the_higher_modules() -> None:
    """ARCHITECTURE.md: core is the lowest layer, so no core file imports mail or outreach."""
    offenders: list[str] = []
    for path in (APP_DIR / "core").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            module = None
            if isinstance(node, ast.ImportFrom) and node.module:
                module = node.module
            elif isinstance(node, ast.Import):
                module = node.names[0].name
            if module and module.startswith(("app.mail", "app.outreach")):
                offenders.append(f"{path.name} imports {module}")
    assert not offenders, offenders
