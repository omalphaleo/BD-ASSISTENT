"""Tests of GET /campaigns/{id}/sending-status and /results.csv on a real PostgreSQL (M5-A8).

Needed because the campaign operation panel and the results download answer "what happened to
each lead's three emails", must keep a rep to their own campaigns while managers and admins read
all (Q-ROLES-03), and the CSV must neutralise formula injection and be audited without personal
data (D-087). Users sign in through a real session cookie; data is synthetic.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.mail import make_planned_messages
from factories.outreach import make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.campaigns.models import Campaign
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import Person
from app.main import app as real_app
from app.outreach import results
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.planning import plan_messages, resolve_campaign_mailbox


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


def test_requires_a_session(db_session: Session, app: FastAPI) -> None:
    """An anonymous request to either route is refused."""
    campaign, _, _ = make_planned_messages(db_session)
    client = _client(db_session, app, None)
    assert client.get(f"/campaigns/{campaign.id}/sending-status").status_code == 401
    assert client.get(f"/campaigns/{campaign.id}/results.csv").status_code == 401


def test_status_has_one_row_per_lead_with_three_step_cells(
    db_session: Session, app: FastAPI
) -> None:
    """One lead with three queue rows gives one item whose cells hold status, time and reason."""
    campaign, _, messages = make_planned_messages(db_session)
    messages[0].status = OutreachMessageStatus.SENT
    messages[0].scheduled_for = datetime(2031, 3, 5, 9, tzinfo=UTC)
    messages[0].sent_at = datetime(2031, 3, 5, 9, 4, tzinfo=UTC)
    messages[1].status = OutreachMessageStatus.DEFERRED
    messages[1].defer_reason = "daily_cap"
    db_session.flush()
    body = (
        _client(db_session, app, _owner(db_session, campaign))
        .get(f"/campaigns/{campaign.id}/sending-status")
        .json()
    )
    assert body["total"] == 1
    assert body["totals"] == {"sent": 1, "deferred": 1, "planned": 1}
    row = body["items"][0]
    assert row["first_email"]["status"] == "sent"
    assert row["first_email"]["when"].startswith("2031-03-05T09:04")  # sent time wins
    assert (row["follow_up_1"]["status"], row["follow_up_1"]["defer_reason"]) == (
        "deferred",
        "daily_cap",
    )
    assert row["follow_up_2"]["status"] == "planned"
    assert "@" in row["recipient_address"]


def test_status_pages_by_lead(db_session: Session, app: FastAPI) -> None:
    """limit and offset page the leads (not the messages); total stays the full lead count."""
    campaign = make_startable_campaign(db_session, leads=2)
    plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    client = _client(db_session, app, _owner(db_session, campaign))
    first = client.get(f"/campaigns/{campaign.id}/sending-status", params={"limit": 1}).json()
    second = client.get(
        f"/campaigns/{campaign.id}/sending-status", params={"limit": 1, "offset": 1}
    ).json()
    assert first["total"] == second["total"] == 2
    assert len(first["items"]) == len(second["items"]) == 1
    assert first["items"][0]["person_id"] != second["items"][0]["person_id"]


def test_status_role_scoping(db_session: Session, app: FastAPI) -> None:
    """The owner and any manager or admin read it; another rep gets a fixed 404."""
    campaign, _, _ = make_planned_messages(db_session)
    url = f"/campaigns/{campaign.id}/sending-status"
    assert _client(db_session, app, _owner(db_session, campaign)).get(url).status_code == 200
    for role in (UserRole.MANAGER, UserRole.ADMIN):
        viewer = make_user(db_session, role=role)
        assert _client(db_session, app, viewer).get(url).status_code == 200
    stranger = _client(db_session, app, make_user(db_session)).get(url)
    assert stranger.status_code == 404
    assert stranger.json()["code"] == "campaign_not_found"


def test_status_unknown_campaign_is_404(db_session: Session, app: FastAPI) -> None:
    """An id that does not exist is the same fixed 404."""
    owner = make_user(db_session)
    response = _client(db_session, app, owner).get(
        "/campaigns/00000000-0000-0000-0000-000000000000/sending-status"
    )
    assert response.status_code == 404


def test_results_csv_has_one_row_per_recipient(db_session: Session, app: FastAPI) -> None:
    """The CSV has the header, one row with step statuses and dates, and an empty reply column."""
    campaign, _, messages = make_planned_messages(db_session)
    messages[0].status = OutreachMessageStatus.SENT
    messages[0].scheduled_for = datetime(2031, 3, 5, 9, tzinfo=UTC)
    messages[0].sent_at = datetime(2031, 3, 5, 9, 4, tzinfo=UTC)
    db_session.flush()
    response = _client(db_session, app, _owner(db_session, campaign)).get(
        f"/campaigns/{campaign.id}/results.csv"
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    lines = response.text.strip().split("\r\n")
    assert lines[0] == ",".join(results.RESULTS_HEADER)
    assert len(lines) == 2
    cells = lines[1].split(",")
    assert "sent" in cells
    assert cells[-1] == ""  # reply_category stays empty until M6


def test_results_csv_neutralises_formula_injection(db_session: Session, app: FastAPI) -> None:
    """A lead name that starts with = is written with a leading apostrophe."""
    campaign, _, messages = make_planned_messages(db_session)
    person = db_session.get(Person, messages[0].person_id)
    person.first_name = "=HYPERLINK(1)"
    db_session.flush()
    response = _client(db_session, app, _owner(db_session, campaign)).get(
        f"/campaigns/{campaign.id}/results.csv"
    )
    assert "'=HYPERLINK(1)" in response.text
    assert "\r\n=HYPERLINK" not in response.text


def test_results_csv_is_audited_without_personal_data(db_session: Session, app: FastAPI) -> None:
    """One audit row holds the campaign id and row count, never an address or a name."""
    campaign, _, messages = make_planned_messages(db_session)
    _client(db_session, app, _owner(db_session, campaign)).get(
        f"/campaigns/{campaign.id}/results.csv"
    )
    events = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.EXPORT_CAMPAIGN_RESULTS_DOWNLOADED)
    ).all()
    assert len(events) == 1
    assert events[0].summary == {"row_count": 1}
    assert events[0].object_id == str(campaign.id)
    person = db_session.get(Person, messages[0].person_id)
    assert person.first_name not in str(events[0].summary)


def test_results_csv_scoping(db_session: Session, app: FastAPI) -> None:
    """Another rep gets 404 and no audit row; a manager and an admin may download."""
    campaign, _, _ = make_planned_messages(db_session)
    url = f"/campaigns/{campaign.id}/results.csv"
    assert _client(db_session, app, make_user(db_session)).get(url).status_code == 404
    for role in (UserRole.MANAGER, UserRole.ADMIN):
        viewer = make_user(db_session, role=role)
        assert _client(db_session, app, viewer).get(url).status_code == 200
    count = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.EXPORT_CAMPAIGN_RESULTS_DOWNLOADED)
    ).all()
    assert len(count) == 2


def test_results_csv_refuses_more_than_the_limit(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Above the row limit the answer is a 422 with the count, and nothing is audited."""
    campaign, _, _ = make_planned_messages(db_session)
    monkeypatch.setattr(results, "MAX_RESULTS_ROWS", 0)
    response = _client(db_session, app, _owner(db_session, campaign)).get(
        f"/campaigns/{campaign.id}/results.csv"
    )
    assert response.status_code == 422
    assert response.json()["code"] == "results_too_large"
    assert not db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.EXPORT_CAMPAIGN_RESULTS_DOWNLOADED)
    ).all()


def test_results_csv_leaves_the_queue_untouched(db_session: Session, app: FastAPI) -> None:
    """Downloading results is read-only: the queue rows keep their status."""
    campaign, _, _ = make_planned_messages(db_session)
    _client(db_session, app, _owner(db_session, campaign)).get(
        f"/campaigns/{campaign.id}/results.csv"
    )
    statuses = db_session.scalars(
        select(OutreachMessage.status).where(OutreachMessage.campaign_id == campaign.id)
    ).all()
    assert set(statuses) == {OutreachMessageStatus.PLANNED}
