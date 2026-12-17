"""Test factories for connected Microsoft mailboxes, their users and signed-in clients (M7-B9).

Needed because the M7 gate, approval and alert tests each rebuilt the same pieces by hand (an
admin, a rep, a mailbox in a given connection status with or without a stored token, a client
signed in through a real session cookie, the graph-mode switch). New M7 tests import them from
here so the setup is written once. Existing M7 test files keep their own copies on purpose
(they belong to other tasks). All data is synthetic; the stored token is a placeholder.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.mail import mailbox_approval
from app.mail.connection_contracts import MailboxEventPayload
from app.mail.models import MailboxToken
from app.main import app as real_app
from app.outreach import mailbox_gate
from app.outreach.models import Mailbox, MailboxConnectionStatus
from factories.core import make_user
from factories.outreach import make_mailbox

# Marker stored instead of a real encrypted refresh token; no test decrypts it.
PLACEHOLDER_TOKEN = b"not-a-real-token"


def make_admin_and_rep(session: Session) -> tuple[User, User]:
    """Insert one active admin and one active rep; returns (admin, rep)."""
    return make_user(session, role=UserRole.ADMIN), make_user(session, role=UserRole.REP)


def make_connected_mailbox(
    session: Session,
    owner: User,
    status: MailboxConnectionStatus = MailboxConnectionStatus.APPROVED,
    *,
    with_token: bool = True,
    **overrides: object,
) -> Mailbox:
    """Insert a mailbox owned by `owner` in the given connection status.

    Args:
        session: The test session.
        owner: The user who "connected" the mailbox.
        status: The connection status to start in.
        with_token: Also store a placeholder refresh-token row (a pending or approved mailbox
            has one in real life; rejected and revoked ones have it deleted).
        **overrides: Any other `Mailbox` column.
    """
    mailbox = make_mailbox(session, owner=owner, connection_status=status, **overrides)
    if with_token:
        session.add(
            MailboxToken(
                mailbox_id=mailbox.id, encrypted_refresh_token=PLACEHOLDER_TOKEN, scope="Mail.Send"
            )
        )
        session.flush()
    return mailbox


def has_stored_token(session: Session, mailbox: Mailbox) -> bool:
    """True if the mailbox still has a stored token row."""
    return (
        session.scalar(select(MailboxToken).where(MailboxToken.mailbox_id == mailbox.id))
        is not None
    )


def signed_in_client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as `user` through a real session cookie (CSRF handled)."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


@pytest.fixture
def graph_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch the Mailbox Approval Gate on, standing in for MAIL_PROVIDER=graph."""
    monkeypatch.setattr(mailbox_gate, "graph_enabled", lambda: True)


@pytest.fixture
def mock_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch the gate off, standing in for the default MAIL_PROVIDER=mock."""
    monkeypatch.setattr(mailbox_gate, "graph_enabled", lambda: False)


@pytest.fixture
def queued_events(monkeypatch: pytest.MonkeyPatch) -> list[MailboxEventPayload]:
    """Stand in for the job queue: records each alert the services would queue, sends nothing."""
    events: list[MailboxEventPayload] = []
    monkeypatch.setattr(mailbox_approval, "queue_mailbox_event", events.append)
    return events


@pytest.fixture
def api_app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()
