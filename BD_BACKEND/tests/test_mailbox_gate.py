"""Tests of the Mailbox Approval Gate rules and campaign-selection enforcement (M7-B1).

Needed because only an approved mailbox may be chosen for, or start, a campaign while
MAIL_PROVIDER=graph (plan 11.4, T-470), and that must hold on the server for a direct API call, not
just in the UI. Covers the gate in both provider modes, the Rep's picker, assigning a mailbox,
starting a campaign and the HTTP answers. Everything uses synthetic users and mailboxes.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_campaign
from factories.core import make_user
from factories.outreach import make_mailbox, make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.outreach import mailbox_gate, mailboxes
from app.outreach.campaign_control import start_campaign
from app.outreach.mailbox_gate import MailboxNotApprovedError, is_sendable, require_sendable
from app.outreach.models import MailboxConnectionStatus, OutreachMessage

NOT_APPROVED = [s for s in MailboxConnectionStatus if s is not MailboxConnectionStatus.APPROVED]


@pytest.fixture
def graph_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch the gate on, standing in for MAIL_PROVIDER=graph without Microsoft settings."""
    monkeypatch.setattr(mailbox_gate, "graph_enabled", lambda: True)


@pytest.fixture
def mock_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch the gate off explicitly, standing in for the default MAIL_PROVIDER=mock."""
    monkeypatch.setattr(mailbox_gate, "graph_enabled", lambda: False)


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


# --- The gate rules ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", list(MailboxConnectionStatus))
def test_mock_mode_never_gates(db_session: Session, mock_mode: None, status) -> None:
    """Mock mode: every status is sendable and require_sendable never raises."""
    mailbox = make_mailbox(db_session, connection_status=status)
    assert is_sendable(mailbox) is True
    require_sendable(mailbox)


def test_graph_mode_allows_only_approved(db_session: Session, graph_mode: None) -> None:
    """Graph mode: approved passes; pending, rejected, revoked and not_connected are refused."""
    approved = make_mailbox(db_session, connection_status=MailboxConnectionStatus.APPROVED)
    assert is_sendable(approved) is True
    require_sendable(approved)
    for status in NOT_APPROVED:
        mailbox = make_mailbox(db_session, connection_status=status)
        assert is_sendable(mailbox) is False
        with pytest.raises(MailboxNotApprovedError):
            require_sendable(mailbox)


# --- The rep's picker ----------------------------------------------------------------------------


def test_picker_hides_unapproved_in_graph_mode(db_session: Session, graph_mode: None) -> None:
    """Default list: approved only; include_unapproved adds the rest with their status."""
    rep = make_user(db_session)
    approved = make_mailbox(
        db_session, owner=rep, connection_status=MailboxConnectionStatus.APPROVED
    )
    pending = make_mailbox(
        db_session, owner=rep, connection_status=MailboxConnectionStatus.PENDING_APPROVAL
    )
    make_mailbox(
        db_session,
        owner=make_user(db_session),
        connection_status=MailboxConnectionStatus.APPROVED,
    )  # another rep's, never listed
    assert [m.id for m in mailboxes.list_own_mailboxes(db_session, rep)] == [approved.id]
    everything = mailboxes.list_own_mailboxes(db_session, rep, include_unapproved=True)
    assert [m.id for m in everything] == [approved.id, pending.id]


def test_picker_unfiltered_in_mock_mode(db_session: Session, mock_mode: None) -> None:
    """Mock mode: not_connected mailboxes (the default) are still offered, as before M7."""
    rep = make_user(db_session)
    mailbox = make_mailbox(db_session, owner=rep)
    assert mailbox.connection_status is MailboxConnectionStatus.NOT_CONNECTED
    assert [m.id for m in mailboxes.list_own_mailboxes(db_session, rep)] == [mailbox.id]


# --- Assigning a mailbox to a campaign -----------------------------------------------------------


@pytest.mark.parametrize("status", NOT_APPROVED)
def test_assign_refuses_unapproved_in_graph_mode(
    db_session: Session, graph_mode: None, status
) -> None:
    """Graph mode: assigning a non-approved own mailbox raises and leaves the campaign unchanged."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    mailbox = make_mailbox(db_session, owner=rep, connection_status=status)
    with pytest.raises(MailboxNotApprovedError):
        mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, mailbox.id)
    assert db_session.get(Campaign, campaign.id).mailbox_id is None


def test_assign_accepts_approved_and_hides_status_of_foreign_mailbox(
    db_session: Session, graph_mode: None
) -> None:
    """An approved own mailbox is assigned; another rep's pending mailbox says "not usable"."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    approved = make_mailbox(
        db_session, owner=rep, connection_status=MailboxConnectionStatus.APPROVED
    )
    mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, approved.id)
    assert db_session.get(Campaign, campaign.id).mailbox_id == approved.id
    foreign = make_mailbox(
        db_session,
        owner=make_user(db_session),
        connection_status=MailboxConnectionStatus.PENDING_APPROVAL,
    )
    with pytest.raises(mailboxes.MailboxNotUsableError):
        mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, foreign.id)


# --- Starting a campaign -------------------------------------------------------------------------


def _set_status(db: Session, campaign: Campaign, status: MailboxConnectionStatus) -> None:
    """Set the status of the rep's only mailbox (the one the start resolves)."""
    mailbox = mailboxes.list_own_mailboxes(
        db, db.get(User, campaign.owner_id), include_unapproved=True
    )[0]
    mailbox.connection_status = status
    db.flush()


@pytest.mark.parametrize("status", NOT_APPROVED)
def test_start_refuses_unapproved_mailbox_and_plans_nothing(
    db_session: Session, graph_mode: None, status
) -> None:
    """No stored mailbox: start resolves the single owned one, refuses it and queues nothing."""
    campaign = make_startable_campaign(db_session)
    _set_status(db_session, campaign, status)
    owner = db_session.get(User, campaign.owner_id)
    with pytest.raises(MailboxNotApprovedError):
        start_campaign(db_session, owner, campaign.id)
    assert db_session.scalars(select(OutreachMessage)).first() is None


def test_start_works_for_approved_and_for_mock_mode(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An approved mailbox starts in graph mode; an unconnected one starts in mock mode."""
    monkeypatch.setattr(mailbox_gate, "graph_enabled", lambda: True)
    graph_campaign = make_startable_campaign(db_session)
    _set_status(db_session, graph_campaign, MailboxConnectionStatus.APPROVED)
    owner = db_session.get(User, graph_campaign.owner_id)
    assert start_campaign(db_session, owner, graph_campaign.id).created_messages == 3
    monkeypatch.setattr(mailbox_gate, "graph_enabled", lambda: False)
    mock_campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, mock_campaign.owner_id)
    assert start_campaign(db_session, owner, mock_campaign.id).created_messages == 3


def test_start_refuses_a_mailbox_revoked_after_assignment(
    db_session: Session, graph_mode: None
) -> None:
    """A campaign with a stored mailbox that was revoked later is refused at start."""
    campaign = make_startable_campaign(db_session)
    _set_status(db_session, campaign, MailboxConnectionStatus.APPROVED)
    owner = db_session.get(User, campaign.owner_id)
    mailbox = mailboxes.list_own_mailboxes(db_session, owner)[0]
    mailboxes.assign_campaign_mailbox(db_session, owner, campaign.id, mailbox.id)
    mailbox.connection_status = MailboxConnectionStatus.REVOKED
    db_session.flush()
    with pytest.raises(MailboxNotApprovedError):
        start_campaign(db_session, owner, campaign.id)


# --- HTTP ----------------------------------------------------------------------------------------


def test_api_answers_409_mailbox_not_approved(
    db_session: Session, app: FastAPI, graph_mode: None
) -> None:
    """Assign and start answer 409 `mailbox_not_approved` with a fixed message and no address."""
    campaign = make_startable_campaign(db_session)
    _set_status(db_session, campaign, MailboxConnectionStatus.PENDING_APPROVAL)
    owner = db_session.get(User, campaign.owner_id)
    mailbox = mailboxes.list_own_mailboxes(db_session, owner, include_unapproved=True)[0]
    client = _client(db_session, app, owner)
    started = client.post(f"/campaigns/{campaign.id}/start")
    assigned = client.put(f"/campaigns/{campaign.id}/mailbox", json={"mailbox_id": str(mailbox.id)})
    for response in (started, assigned):
        assert response.status_code == 409
        assert response.json()["code"] == "mailbox_not_approved"
        assert mailbox.address not in response.text


def test_api_picker_and_status_fields(db_session: Session, app: FastAPI, graph_mode: None) -> None:
    """The picker hides pending by default, lists it with its status on request, and the admin
    list carries connection_status too."""
    rep = make_user(db_session)
    make_mailbox(db_session, owner=rep, connection_status=MailboxConnectionStatus.PENDING_APPROVAL)
    client = _client(db_session, app, rep)
    assert client.get("/sending/own-mailboxes").json()["items"] == []
    items = client.get("/sending/own-mailboxes?include_unapproved=true").json()["items"]
    assert [i["connection_status"] for i in items] == ["pending_approval"]
    admin_client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    listed = admin_client.get("/sending/mailboxes").json()["items"]
    assert listed[0]["connection_status"] == "pending_approval"
