"""Tests that GET /campaigns shows each campaign's sender mailbox (T-245).

Needed so the Campaigns page can show which mailbox every campaign sends from without opening
each one: the list items must carry the chosen mailbox's address and display name (also when it
differs from the owner's sign-in email) and stay empty while no mailbox is chosen. Users,
mailboxes and campaigns are synthetic; sign-in uses a real session cookie.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_campaign
from factories.core import make_user
from factories.outreach import make_mailbox
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

CAMPAIGNS_URL = "/campaigns"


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


def test_list_returns_the_chosen_mailbox_even_when_it_differs_from_the_owner(
    db_session: Session, app: FastAPI
) -> None:
    """The item carries the mailbox address and display name, not the owner's email."""
    rep = make_user(db_session)
    mailbox = make_mailbox(
        db_session, owner=None, address="sales@mailbox.example.com", display_name="Sales team"
    )
    make_campaign(db_session, owner=rep, mailbox_id=mailbox.id)

    items = _client(db_session, app, rep).get(CAMPAIGNS_URL).json()["items"]

    assert items[0]["mailbox_email"] == "sales@mailbox.example.com"
    assert items[0]["mailbox_display_name"] == "Sales team"
    assert items[0]["mailbox_email"] != items[0]["owner"]["email"]


def test_list_leaves_mailbox_empty_while_none_is_chosen(db_session: Session, app: FastAPI) -> None:
    """A campaign without a mailbox shows null mailbox fields (the page renders a dash)."""
    rep = make_user(db_session)
    make_campaign(db_session, owner=rep)

    item = _client(db_session, app, rep).get(CAMPAIGNS_URL).json()["items"][0]

    assert item["mailbox_id"] is None
    assert item["mailbox_email"] is None
    assert item["mailbox_display_name"] is None


def test_admin_list_matches_each_campaign_to_its_own_mailbox(
    db_session: Session, app: FastAPI
) -> None:
    """With several campaigns, an admin sees each one's own mailbox (one lookup for the page)."""
    first_rep, second_rep = make_user(db_session), make_user(db_session)
    first_box = make_mailbox(db_session, owner=first_rep, address="first@mailbox.example.com")
    second_box = make_mailbox(db_session, owner=second_rep, address="second@mailbox.example.com")
    first = make_campaign(db_session, owner=first_rep, mailbox_id=first_box.id)
    second = make_campaign(db_session, owner=second_rep, mailbox_id=second_box.id)

    admin = make_user(db_session, role=UserRole.ADMIN)
    items = _client(db_session, app, admin).get(CAMPAIGNS_URL).json()["items"]

    by_id = {item["id"]: item["mailbox_email"] for item in items}
    assert by_id[str(first.id)] == "first@mailbox.example.com"
    assert by_id[str(second.id)] == "second@mailbox.example.com"
