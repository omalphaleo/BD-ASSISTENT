"""Tests of GET /outbox and GET /outbox/{id} on a real PostgreSQL (M5-A6).

Needed because the Outbox shows what is queued, why a message waits and what a sent email looked
like, and must keep a rep to their own campaigns while managers and admins read all (M5-A6
decision 7, Q-ROLES-03). Also covers the filters, paging, the "would be blocked in real mode"
badge (decision 6, D-081) and the fixed 404 and 409 answers. Users sign in through a real
session cookie; data is synthetic.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_setting, make_user
from factories.mail import make_planned_messages
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import PersonEmail
from app.mail.senders import deliver_message
from app.main import app as real_app
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.settings import TEST_RECIPIENTS_KEY


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _owner(db: Session, campaign: Campaign) -> User:
    """The campaign's owning rep."""
    return db.get(User, campaign.owner_id)


def test_list_requires_a_session(db_session: Session, app: FastAPI) -> None:
    """An anonymous request is refused."""
    assert _client(db_session, app, None).get("/outbox").status_code == 401


def test_a_rep_sees_only_own_campaigns_and_others_see_all(
    db_session: Session, app: FastAPI
) -> None:
    """The owner sees their 3 messages, another rep none, a manager and an admin all 6."""
    first, _, _ = make_planned_messages(db_session)
    make_planned_messages(db_session)
    mine = _client(db_session, app, _owner(db_session, first)).get("/outbox").json()
    assert mine["total"] == 3
    assert {item["campaign_id"] for item in mine["items"]} == {str(first.id)}
    stranger = _client(db_session, app, make_user(db_session)).get("/outbox").json()
    assert stranger["total"] == 0
    for role in (UserRole.MANAGER, UserRole.ADMIN):
        viewer = make_user(db_session, role=role)
        assert _client(db_session, app, viewer).get("/outbox").json()["total"] == 6


def test_list_shows_the_defer_reason_and_step(db_session: Session, app: FastAPI) -> None:
    """A deferred message shows why it waits, so the Outbox explains the delay."""
    campaign, _, messages = make_planned_messages(db_session)
    messages[0].status = OutreachMessageStatus.DEFERRED
    messages[0].defer_reason = "daily_cap"
    db_session.flush()
    body = _client(db_session, app, _owner(db_session, campaign)).get("/outbox").json()
    deferred = [i for i in body["items"] if i["status"] == "deferred"]
    assert [(i["defer_reason"], i["step"]) for i in deferred] == [("daily_cap", "first_email")]
    assert deferred[0]["has_copy"] is False


def test_filters_by_status_step_and_campaign(db_session: Session, app: FastAPI) -> None:
    """Each filter narrows the list; another campaign's id returns nothing for the rep."""
    campaign, mailbox, messages = make_planned_messages(db_session)
    other, _, _ = make_planned_messages(
        db_session, owner=_owner(db_session, campaign), reuse_mailbox=mailbox
    )
    messages[2].status = OutreachMessageStatus.HELD
    db_session.flush()
    client = _client(db_session, app, _owner(db_session, campaign))
    assert client.get("/outbox", params={"status": "held"}).json()["total"] == 1
    assert client.get("/outbox", params={"step": "follow_up_1"}).json()["total"] == 2
    one = client.get("/outbox", params={"campaign_id": str(other.id)}).json()
    assert one["total"] == 3
    assert {i["campaign_id"] for i in one["items"]} == {str(other.id)}


def test_date_filter_uses_the_scheduled_time_and_includes_the_last_day(
    db_session: Session, app: FastAPI
) -> None:
    """The date range is inclusive of date_to and uses sent, else scheduled, else planned time."""
    campaign, _, messages = make_planned_messages(db_session)
    for message in messages:
        message.planned_for = datetime(2031, 1, 1, tzinfo=UTC)
    messages[0].status = OutreachMessageStatus.SCHEDULED
    messages[0].scheduled_for = datetime(2031, 3, 5, 23, 59, tzinfo=UTC)
    db_session.flush()
    client = _client(db_session, app, _owner(db_session, campaign))
    window = {"date_from": "2031-03-05", "date_to": "2031-03-05"}
    body = client.get("/outbox", params=window).json()
    assert [i["message_id"] for i in body["items"]] == [str(messages[0].id)]
    assert client.get("/outbox", params={"date_to": "2031-03-04"}).json()["total"] == 2


def test_paging_reports_total_and_pages(db_session: Session, app: FastAPI) -> None:
    """limit and offset page the list while total stays the full count."""
    campaign, _, _ = make_planned_messages(db_session)
    client = _client(db_session, app, _owner(db_session, campaign))
    page = client.get("/outbox", params={"limit": 2, "offset": 2}).json()
    assert (page["total"], page["limit"], page["offset"], len(page["items"])) == (3, 2, 2, 1)
    assert client.get("/outbox", params={"limit": 0}).status_code == 422


def test_detail_before_the_send_is_409_and_after_it_shows_the_email(
    db_session: Session, app: FastAPI
) -> None:
    """An unsent row answers 409 not_sent; a sent one returns both bodies and the headers."""
    campaign, mailbox, messages = make_planned_messages(db_session)
    client = _client(db_session, app, _owner(db_session, campaign))
    early = client.get(f"/outbox/{messages[0].id}")
    assert (early.status_code, early.json()["code"]) == (409, "not_sent")
    deliver_message(db_session, messages[0])
    detail = client.get(f"/outbox/{messages[0].id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["has_copy"] is True
    assert "Unsubscribe" in body["html_body"]
    assert body["text_body"].startswith("Hi Ada")
    assert body["headers"]["From"] == mailbox.address
    assert body["internet_message_id"].endswith(f"@{mailbox.address.split('@')[1]}>")


def test_detail_of_another_reps_message_is_404_and_unknown_id_too(
    db_session: Session, app: FastAPI
) -> None:
    """Another rep's message looks exactly like an unknown one; a manager can open it."""
    campaign, _, messages = make_planned_messages(db_session)
    deliver_message(db_session, messages[0])
    stranger = _client(db_session, app, make_user(db_session))
    denied = stranger.get(f"/outbox/{messages[0].id}")
    assert (denied.status_code, denied.json()["code"]) == (404, "message_not_found")
    unknown = stranger.get("/outbox/00000000-0000-0000-0000-000000000000")
    assert unknown.json() == denied.json()
    manager = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    assert manager.get(f"/outbox/{messages[0].id}").status_code == 200


def test_real_mode_badge_follows_the_test_recipient_list(db_session: Session, app: FastAPI) -> None:
    """An address outside the test list is flagged; one on the list is not (D-081)."""
    campaign, _, messages = make_planned_messages(db_session)
    client = _client(db_session, app, _owner(db_session, campaign))
    assert client.get("/outbox").json()["items"][0]["would_be_blocked_in_real_mode"] is True
    address = db_session.get(PersonEmail, messages[0].person_email_id).address
    make_setting(db_session, key=TEST_RECIPIENTS_KEY, value=[address.lower()], version=1)
    items = {
        i["message_id"]: i["would_be_blocked_in_real_mode"]
        for i in client.get("/outbox").json()["items"]
    }
    assert items[str(messages[0].id)] is False


def test_reading_the_outbox_changes_nothing(db_session: Session, app: FastAPI) -> None:
    """The list and detail are read-only: no queue row changes."""
    campaign, _, messages = make_planned_messages(db_session)
    deliver_message(db_session, messages[0])
    before = [(m.status, m.attempts, m.updated_at) for m in messages]
    client = _client(db_session, app, _owner(db_session, campaign))
    client.get("/outbox")
    client.get(f"/outbox/{messages[0].id}")
    db_session.expire_all()
    rows = db_session.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    )
    assert sorted(((m.status, m.attempts, m.updated_at) for m in rows), key=str) == sorted(
        before, key=str
    )
