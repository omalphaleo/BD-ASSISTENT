"""Tests of the /campaigns start, pause, resume and estimate routes on a real PostgreSQL (M5-A4).

Needed because the routes are thin wrappers that must map every service error to a fixed, typed
answer the screen can tell apart (403 read-only role, 404 unknown or another rep's campaign, 409
wrong state, no mailbox, ambiguous mailbox or nothing to plan), require a session, and never echo
input. Users are synthetic and sign in through a real session cookie.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.outreach import make_mailbox, make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app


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


def test_start_pause_resume_round_trip(db_session: Session, app: FastAPI) -> None:
    """The owner starts (3 messages), pauses (3 held) and resumes (3 planned) over HTTP."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, _owner(db_session, campaign))
    started = client.post(f"/campaigns/{campaign.id}/start")
    assert started.status_code == 200
    assert started.json() == {
        "status": "running",
        "planned_leads": 1,
        "created_messages": 3,
        "skipped": {},
    }
    paused = client.post(f"/campaigns/{campaign.id}/pause")
    assert (paused.status_code, paused.json()) == (200, {"status": "paused", "held_messages": 3})
    resumed = client.post(f"/campaigns/{campaign.id}/resume")
    assert (resumed.status_code, resumed.json()) == (
        200,
        {"status": "running", "resumed_messages": 3},
    )


def test_signed_out_callers_get_401(db_session: Session, app: FastAPI) -> None:
    """No session, no access: the estimate answers 401, and the CSRF check turns an anonymous
    POST away (403) before it reaches the handler."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, None)
    assert client.get(f"/campaigns/{campaign.id}/estimate").status_code == 401
    for action in ("start", "pause", "resume"):
        assert client.post(f"/campaigns/{campaign.id}/{action}").status_code in (401, 403)


def test_manager_cannot_change_but_can_read_the_estimate(db_session: Session, app: FastAPI) -> None:
    """Start, pause and resume answer 403 to a manager; the estimate answers 200."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    for action in ("start", "pause", "resume"):
        assert client.post(f"/campaigns/{campaign.id}/{action}").status_code == 403
    assert client.get(f"/campaigns/{campaign.id}/estimate").status_code == 200


def test_admin_cannot_start_but_may_pause_and_resume(db_session: Session, app: FastAPI) -> None:
    """Admin: start answers 403; pause and resume pass the permission (409 state, not 403)."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    assert client.post(f"/campaigns/{campaign.id}/start").status_code == 403
    for action in ("pause", "resume"):
        response = client.post(f"/campaigns/{campaign.id}/{action}")
        assert (response.status_code, response.json()["code"]) == (409, "campaign_state")
    assert client.get(f"/campaigns/{campaign.id}/estimate").status_code == 200


def test_another_rep_gets_a_fixed_404(db_session: Session, app: FastAPI) -> None:
    """A rep who does not own the campaign cannot tell it exists."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, make_user(db_session))
    for method, path in (("post", "start"), ("get", "estimate")):
        response = getattr(client, method)(f"/campaigns/{campaign.id}/{path}")
        assert response.status_code == 404
        assert response.json()["code"] == "campaign_not_found"


def test_wrong_state_is_409_campaign_state(db_session: Session, app: FastAPI) -> None:
    """Pausing an approved campaign and starting twice both answer 409 campaign_state."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, _owner(db_session, campaign))
    assert client.post(f"/campaigns/{campaign.id}/pause").json()["code"] == "campaign_state"
    client.post(f"/campaigns/{campaign.id}/start")
    second = client.post(f"/campaigns/{campaign.id}/start")
    assert (second.status_code, second.json()["code"]) == (409, "campaign_state")


def test_no_mailbox_and_ambiguous_mailbox_are_409(db_session: Session, app: FastAPI) -> None:
    """No active mailbox answers no_mailbox; two active ones answer ambiguous_mailbox."""
    campaign = make_startable_campaign(db_session, with_mailbox=False)
    client = _client(db_session, app, _owner(db_session, campaign))
    assert client.post(f"/campaigns/{campaign.id}/start").json()["code"] == "no_mailbox"
    owner = _owner(db_session, campaign)
    make_mailbox(db_session, owner=owner)
    make_mailbox(db_session, owner=owner)
    response = client.post(f"/campaigns/{campaign.id}/start")
    assert (response.status_code, response.json()["code"]) == (409, "ambiguous_mailbox")


def test_nothing_to_plan_is_409_with_the_skip_counts(db_session: Session, app: FastAPI) -> None:
    """When every lead is skipped the answer carries the reasons and the campaign stays approved."""
    from sqlalchemy import select

    from app.leads.models import PersonEmail

    campaign = make_startable_campaign(db_session)
    for email in db_session.scalars(select(PersonEmail)):
        email.is_invalid = True
    db_session.flush()
    response = _client(db_session, app, _owner(db_session, campaign)).post(
        f"/campaigns/{campaign.id}/start"
    )
    assert response.status_code == 409
    assert response.json()["code"] == "no_plannable_leads"
    assert response.json()["skipped"] == {"no_usable_email": 1}


def test_estimate_body_has_the_dates_warnings_and_assumptions(
    db_session: Session, app: FastAPI
) -> None:
    """The estimate answers dates as ISO text and lists its warnings and assumptions."""
    campaign = make_startable_campaign(db_session)
    campaign.target_completion_date = campaign.created_at.date()
    db_session.flush()
    response = _client(db_session, app, _owner(db_session, campaign)).get(
        f"/campaigns/{campaign.id}/estimate"
    )
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "approved"
    assert len(body["estimated_end_date"]) == len("2026-01-01")
    assert body["sequence_calendar_days"] == 7
    assert "ignores_other_campaigns_load" in body["assumptions"]
    assert "target_not_met" in body["warnings"]


def test_undo_after_start_is_409(db_session: Session, app: FastAPI) -> None:
    """The undo route answers 409 once the campaign has started (decision 2)."""
    from sqlalchemy import select

    from app.campaigns.models import EmailSequence

    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, _owner(db_session, campaign))
    client.post(f"/campaigns/{campaign.id}/start")
    sequence = db_session.scalars(select(EmailSequence)).first()
    response = client.post(f"/sequences/{sequence.id}/undo-approval")
    assert response.status_code == 409
