"""Tests for the primary mailbox: choosing it (rep and admin) and sending approval email from it.

Needed to prove that an owner with several connected mailboxes can mark exactly one as primary
(setting a new one clears the old), that nobody can touch another user's mailbox or a mailbox
that is not connected, that disconnecting clears the flag, and that the approval-request email
leaves from the primary mailbox instead of the first one. Data is synthetic; nothing touches the
network.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_campaign
from factories.core import make_user
from factories.mailbox_connections import make_connected_mailbox
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.mail import connections
from app.main import app as real_app
from app.notifications import approval_email
from app.notifications.approval_email import find_sender_mailbox
from app.outreach.models import Mailbox, MailboxConnectionStatus

BASE = "/mailbox-connections"


@pytest.fixture
def api(db_session: Session) -> Iterator[FastAPI]:
    """The real app on the test session."""

    def override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(db: Session, app: FastAPI, user: User) -> CsrfTestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _primaries(db: Session, owner: User) -> list[Mailbox]:
    """The owner's mailboxes currently flagged primary, re-read from the database."""
    db.expire_all()
    return list(
        db.scalars(
            select(Mailbox).where(Mailbox.owner_id == owner.id, Mailbox.is_primary.is_(True))
        )
    )


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.ADMIN])
def test_rep_and_admin_can_choose_and_change_their_primary(
    db_session: Session, api: FastAPI, role: UserRole
) -> None:
    """Both roles: pick one (flag set), pick another (the first is cleared, only one remains)."""
    owner = make_user(db_session, role=role)
    first = make_connected_mailbox(db_session, owner)
    second = make_connected_mailbox(db_session, owner)
    db_session.commit()
    client = _client(db_session, api, owner)

    answer = client.post(f"{BASE}/{first.id}/make-primary")
    assert answer.status_code == 200 and answer.json()["is_primary"] is True
    assert [m.id for m in _primaries(db_session, owner)] == [first.id]

    answer = client.post(f"{BASE}/{second.id}/make-primary")
    assert answer.status_code == 200
    assert [m.id for m in _primaries(db_session, owner)] == [second.id]
    listed = {i["mailbox_id"]: i["is_primary"] for i in client.get(BASE).json()["items"]}
    assert listed == {str(first.id): False, str(second.id): True}


def test_choosing_the_same_primary_twice_writes_one_audit_row(
    db_session: Session, api: FastAPI
) -> None:
    """A repeat is a no-op: still primary, no second audit event."""
    owner = make_user(db_session)
    mailbox = make_connected_mailbox(db_session, owner)
    db_session.commit()
    client = _client(db_session, api, owner)

    client.post(f"{BASE}/{mailbox.id}/make-primary")
    assert client.post(f"{BASE}/{mailbox.id}/make-primary").status_code == 200

    rows = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "mailbox.primary_set")
    ).all()
    assert len(rows) == 1 and rows[0].object_id == str(mailbox.id)


def test_another_users_mailbox_is_404_and_stays_unchanged(
    db_session: Session, api: FastAPI
) -> None:
    """Making someone else's mailbox primary answers 404 and changes nothing."""
    owner, intruder = make_user(db_session), make_user(db_session)
    mailbox = make_connected_mailbox(db_session, owner)
    db_session.commit()

    answer = _client(db_session, api, intruder).post(f"{BASE}/{mailbox.id}/make-primary")

    assert answer.status_code == 404
    assert _primaries(db_session, owner) == []


@pytest.mark.parametrize(
    "status", [MailboxConnectionStatus.NOT_CONNECTED, MailboxConnectionStatus.REVOKED]
)
def test_a_mailbox_that_is_not_connected_cannot_be_primary(
    db_session: Session, api: FastAPI, status: MailboxConnectionStatus
) -> None:
    """Not connected or revoked: 409 mailbox_not_connected, nothing flagged."""
    owner = make_user(db_session)
    mailbox = make_connected_mailbox(db_session, owner, status, with_token=False)
    db_session.commit()

    answer = _client(db_session, api, owner).post(f"{BASE}/{mailbox.id}/make-primary")

    assert answer.status_code == 409 and answer.json()["code"] == "mailbox_not_connected"
    assert _primaries(db_session, owner) == []


def test_a_manager_is_refused(db_session: Session, api: FastAPI) -> None:
    """Managers have no mailboxes to connect, so the route is 403 for them."""
    manager = make_user(db_session, role=UserRole.MANAGER)

    answer = _client(db_session, api, manager).post(
        f"{BASE}/00000000-0000-0000-0000-000000000001/make-primary"
    )

    assert answer.status_code == 403


def test_disconnecting_the_primary_clears_the_flag(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After disconnect the mailbox is no longer primary, so the owner must pick again."""
    monkeypatch.setattr(connections, "graph_enabled", lambda: True)
    owner = make_user(db_session)
    mailbox = make_connected_mailbox(db_session, owner)
    connections.set_primary(db_session, owner, mailbox.id)

    connections.disconnect(db_session, owner, mailbox.id)

    assert _primaries(db_session, owner) == []


def test_approval_email_leaves_from_the_primary_mailbox(db_session: Session) -> None:
    """The primary wins over an older mailbox and over the campaign's own mailbox."""
    rep = make_user(db_session)
    older = make_connected_mailbox(db_session, rep)
    primary = make_connected_mailbox(db_session, rep)
    campaign = make_campaign(db_session, owner=rep, mailbox_id=older.id)
    db_session.commit()
    assert find_sender_mailbox(db_session, campaign, rep).id == older.id  # no primary yet

    connections.set_primary(db_session, rep, primary.id)

    assert find_sender_mailbox(db_session, campaign, rep).id == primary.id


def test_a_primary_that_cannot_send_falls_back(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Graph mode: a primary still pending approval is skipped for the approved mailbox."""
    monkeypatch.setattr(approval_email, "graph_enabled", lambda: True)
    rep = make_user(db_session)
    approved = make_connected_mailbox(db_session, rep)
    pending = make_connected_mailbox(db_session, rep, MailboxConnectionStatus.PENDING_APPROVAL)
    campaign = make_campaign(db_session, owner=rep)
    db_session.commit()
    connections.set_primary(db_session, rep, pending.id)

    assert find_sender_mailbox(db_session, campaign, rep).id == approved.id
