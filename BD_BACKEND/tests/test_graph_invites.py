"""Tests for mail/graph_invites.py and the Graph branch of invites/user_invites (M7-A8).

Needed to prove the staff invite is really handed to Microsoft Graph from the admin's approved
mailbox, that its temporary password is never stored, logged or put in an error, that every Graph
failure becomes the right clean error with nothing created, and that mock mode is unchanged.
Microsoft is replaced by an in-memory fake client; nothing touches the network. Data is synthetic.
"""

import logging
import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.core.passwords import hash_password
from app.db import get_session
from app.mail import invites, user_invites
from app.mail.connection_contracts import (
    GraphAuthError,
    GraphError,
    GraphPermanentError,
    GraphThrottledError,
    GraphTransientError,
)
from app.mail.graph_invites import GraphInviteSender
from app.mail.invites import (
    INVITE_SUBJECT,
    PASSWORD_REDACTED,
    InviteEmail,
    MockInviteSender,
    get_invite_sender,
)
from app.mail.models import SystemEmail
from app.main import app as real_app
from app.outreach.models import Mailbox, MailboxConnectionStatus

SECRET = "Abc-123-secret-XYZ"
ADMIN_ADDRESS = "admin-box@example.com"
NEW_USER = "new.rep@example.com"


class FakeGraphClient:
    """Stands in for GraphClient: records each send_mail call, or raises a chosen GraphError."""

    def __init__(self, failure: GraphError | None = None) -> None:
        self.failure = failure
        self.sent: list[dict[str, str]] = []

    def send_mail(self, *, subject: str, html_body: str, to_address: str) -> None:
        """Record the call (or fail like Microsoft would)."""
        if self.failure is not None:
            raise self.failure
        self.sent.append({"subject": subject, "html_body": html_body, "to_address": to_address})


def _email(mailbox_id: uuid.UUID | None, created_by_id: uuid.UUID) -> InviteEmail:
    """A synthetic invite whose password is the SECRET marker."""
    return InviteEmail(
        mailbox_id=mailbox_id,
        from_address=ADMIN_ADDRESS,
        to_address=NEW_USER,
        recipient_name="New Rep",
        admin_name="Ada Admin",
        login_url="https://bd.example.com/login",
        temporary_password=SECRET,
        lifetime_hours=48,
        created_by_id=created_by_id,
    )


def _admin(
    db: Session, status: MailboxConnectionStatus = MailboxConnectionStatus.APPROVED
) -> tuple[User, Mailbox]:
    """A committed admin with one active mailbox in the given connection status."""
    admin = User(
        email="admin@example.com",
        name="Ada Admin",
        password_hash=hash_password("an-old-password-123"),
        role=UserRole.ADMIN,
        is_active=True,
        must_change_password=False,
    )
    db.add(admin)
    db.flush()
    mailbox = Mailbox(address=ADMIN_ADDRESS, owner_id=admin.id, connection_status=status)
    db.add(mailbox)
    db.commit()
    return admin, mailbox


@pytest.fixture
def graph_mode(monkeypatch: pytest.MonkeyPatch) -> FakeGraphClient:
    """Switch the invite path to graph mode with one shared fake client."""
    fake = FakeGraphClient()
    monkeypatch.setattr(invites, "graph_enabled", lambda: True)
    monkeypatch.setattr(user_invites, "graph_enabled", lambda: True)
    monkeypatch.setattr("app.mail.graph_invites.client_for_mailbox", lambda _mailbox_id: fake)
    return fake


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app on the test session, with no SYSTEM_SENDER_EMAIL configured."""

    def override() -> Iterator[Session]:
        yield db_session

    settings = get_settings().model_copy(update={"system_sender_email": None})
    real_app.dependency_overrides[get_session] = override
    real_app.dependency_overrides[get_settings] = lambda: settings
    yield real_app
    real_app.dependency_overrides.clear()


def _signed_in(db: Session, app: FastAPI, user: User) -> CsrfTestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _count(db: Session, model: type) -> int:
    """How many rows a table holds."""
    return db.scalar(select(func.count()).select_from(model)) or 0


# --- the sender ------------------------------------------------------------------------------


def test_send_delivers_the_password_and_stores_a_redacted_record(db_session: Session) -> None:
    """The sent body has the password; the stored row has the marker, the mailbox, no secret."""
    admin, mailbox = _admin(db_session)
    fake = FakeGraphClient()

    result = GraphInviteSender(db_session, lambda _id: fake).send(_email(mailbox.id, admin.id))

    assert len(fake.sent) == 1
    assert fake.sent[0]["subject"] == INVITE_SUBJECT
    assert fake.sent[0]["to_address"] == NEW_USER
    assert SECRET in fake.sent[0]["html_body"]
    stored = db_session.scalars(select(SystemEmail)).one()
    assert stored.internet_message_id == result.message_id
    assert stored.mailbox_id == mailbox.id
    assert PASSWORD_REDACTED in stored.body_text
    assert SECRET not in stored.body_text + stored.body_html


def test_send_does_not_commit(db_session: Session) -> None:
    """The record is flushed only: the caller commits it with the user."""
    admin, mailbox = _admin(db_session)

    GraphInviteSender(db_session, lambda _id: FakeGraphClient()).send(_email(mailbox.id, admin.id))

    assert db_session.in_transaction()


def test_a_recipient_off_the_test_list_is_still_sent(db_session: Session) -> None:
    """M7-D10: invites are staff mail, so the D-081 test-recipient list does not hold them back."""
    admin, mailbox = _admin(db_session)
    fake = FakeGraphClient()

    GraphInviteSender(db_session, lambda _id: fake).send(_email(mailbox.id, admin.id))

    assert fake.sent[0]["to_address"] == NEW_USER  # the test-recipient list is empty here


@pytest.mark.parametrize(
    "failure",
    [
        GraphAuthError(),
        GraphThrottledError(retry_after_seconds=5),
        GraphTransientError("server_error"),
        GraphPermanentError("rejected_by_graph"),
    ],
)
def test_a_graph_failure_propagates_and_leaves_no_record(
    db_session: Session, failure: GraphError
) -> None:
    """Any Graph failure is raised unchanged and no system_emails row is stored."""
    admin, mailbox = _admin(db_session)
    sender = GraphInviteSender(db_session, lambda _id: FakeGraphClient(failure))

    with pytest.raises(GraphError):
        sender.send(_email(mailbox.id, admin.id))

    assert _count(db_session, SystemEmail) == 0


def test_an_invite_without_a_mailbox_is_refused(db_session: Session) -> None:
    """Graph mode has no system-address fallback: a mailbox-less invite fails closed."""
    admin, _ = _admin(db_session)

    with pytest.raises(GraphPermanentError) as caught:
        GraphInviteSender(db_session, lambda _id: FakeGraphClient()).send(_email(None, admin.id))

    assert caught.value.reason == "no_sender_mailbox"


def test_the_provider_switch_picks_the_sender(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mock mode returns the mock; graph mode returns the Graph sender."""
    assert isinstance(get_invite_sender(db_session), MockInviteSender)
    monkeypatch.setattr(invites, "graph_enabled", lambda: True)
    assert isinstance(get_invite_sender(db_session), GraphInviteSender)


# --- create user / resend invite in graph mode -----------------------------------------------


def test_create_user_sends_from_the_approved_mailbox_and_never_stores_the_password(
    app: FastAPI,
    db_session: Session,
    graph_mode: FakeGraphClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Create user: 201, one Graph send, the redacted record, and no password in DB or logs."""
    admin, mailbox = _admin(db_session)
    caplog.set_level(logging.DEBUG)

    response = _signed_in(db_session, app, admin).post(
        "/users", json={"name": "New Rep", "email": NEW_USER, "role": "rep"}
    )

    assert response.status_code == 201
    assert len(graph_mode.sent) == 1
    sent_html = graph_mode.sent[0]["html_body"]
    password = sent_html.split("<code>")[1].split("</code>")[0]
    stored = db_session.scalars(select(SystemEmail)).one()
    assert stored.mailbox_id == mailbox.id
    assert password not in stored.body_html + stored.body_text
    assert password not in response.text
    assert password not in caplog.text
    audit_text = " ".join(str(row.summary) for row in db_session.scalars(select(AuditLog)))
    assert password not in audit_text


def test_create_user_is_refused_without_an_approved_mailbox(
    app: FastAPI, db_session: Session, graph_mode: FakeGraphClient
) -> None:
    """Graph mode: a pending mailbox gives 409 and creates nothing, even with a system address."""
    admin, _ = _admin(db_session, MailboxConnectionStatus.PENDING_APPROVAL)
    settings = get_settings().model_copy(update={"system_sender_email": "no-reply@example.com"})
    app.dependency_overrides[get_settings] = lambda: settings
    users_before = _count(db_session, User)

    response = _signed_in(db_session, app, admin).post(
        "/users", json={"name": "New Rep", "email": NEW_USER, "role": "rep"}
    )

    assert response.status_code == 409
    assert _count(db_session, User) == users_before
    assert graph_mode.sent == []


def test_a_second_approved_mailbox_is_used_when_the_oldest_is_not_approved(
    app: FastAPI, db_session: Session, graph_mode: FakeGraphClient
) -> None:
    """The invite goes out from the oldest *approved* mailbox, not simply the oldest one."""
    admin, _ = _admin(db_session, MailboxConnectionStatus.REVOKED)
    approved = Mailbox(
        address="second@example.com",
        owner_id=admin.id,
        connection_status=MailboxConnectionStatus.APPROVED,
    )
    db_session.add(approved)
    db_session.commit()

    response = _signed_in(db_session, app, admin).post(
        "/users", json={"name": "New Rep", "email": NEW_USER, "role": "rep"}
    )

    assert response.status_code == 201
    assert db_session.scalars(select(SystemEmail)).one().mailbox_id == approved.id


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (GraphAuthError(), 409),
        (GraphThrottledError(retry_after_seconds=5), 502),
        (GraphTransientError("server_error"), 502),
        (GraphPermanentError("rejected_by_graph"), 502),
    ],
)
def test_a_graph_failure_is_a_clean_error_and_nothing_is_created(
    app: FastAPI,
    db_session: Session,
    graph_mode: FakeGraphClient,
    failure: GraphError,
    status: int,
) -> None:
    """Reconnect-needed is 409, any other Graph failure 502; no user, record or Microsoft detail."""
    admin, _ = _admin(db_session)
    graph_mode.failure = failure
    users_before = _count(db_session, User)

    response = _signed_in(db_session, app, admin).post(
        "/users", json={"name": "New Rep", "email": NEW_USER, "role": "rep"}
    )

    assert response.status_code == status
    assert _count(db_session, User) == users_before
    assert _count(db_session, SystemEmail) == 0
    assert failure.reason not in response.text


def test_resend_invite_goes_through_graph_and_a_failure_keeps_the_old_password(
    app: FastAPI, db_session: Session, graph_mode: FakeGraphClient
) -> None:
    """Resend: 200 and one Graph send; when Graph fails the target is left untouched (502)."""
    admin, _ = _admin(db_session)
    target = User(
        email="target@example.com",
        name="Target",
        password_hash=hash_password("an-old-password-123"),
        role=UserRole.REP,
        is_active=True,
        must_change_password=False,
    )
    db_session.add(target)
    db_session.commit()
    client = _signed_in(db_session, app, admin)

    assert client.post(f"/users/{target.id}/resend-invite").status_code == 200
    assert len(graph_mode.sent) == 1

    old_hash = target.password_hash
    graph_mode.failure = GraphTransientError("server_error")
    assert client.post(f"/users/{target.id}/resend-invite").status_code == 502
    db_session.refresh(target)
    assert target.password_hash == old_hash
