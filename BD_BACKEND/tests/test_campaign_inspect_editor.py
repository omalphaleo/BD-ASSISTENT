"""Tests of the monitor's inspect editor: whole-sequence view, section edits, AI assist, gating.

Needed because editing an unsent email from the monitor must behave like Draft Review (the composer
rebuilds the text, the checks re-run, only AI sections change) while also forcing admin approval
and never touching an email that already went out. Synthetic data; the drafting engine is the
deterministic fake, so no real AI is called.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import FakeDraftingEngine
from factories.core import make_user
from factories.outreach import make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignStatus
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.outreach.control_api import get_monitor_engine
from app.outreach.models import OutreachMessage, OutreachMessageStatus


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's session and the fake drafting engine."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_monitor_engine] = lambda: FakeDraftingEngine()
    yield real_app
    real_app.dependency_overrides.clear()


def _client(db: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _paused(db: Session, app: FastAPI) -> tuple[Campaign, TestClient]:
    """A started, then paused campaign (3 held emails) and the owner's client."""
    campaign = make_startable_campaign(db)
    client = _client(db, app, db.get(User, campaign.owner_id))
    client.post(f"/campaigns/{campaign.id}/start")
    client.post(f"/campaigns/{campaign.id}/pause")
    return campaign, client


def _inspect(client: TestClient, campaign: Campaign, db: Session) -> dict:
    """The inspect view opened from the campaign's first queue row."""
    message = db.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    ).first()
    response = client.get(f"/campaigns/{campaign.id}/messages/{message.id}/inspect")
    assert response.status_code == 200
    return response.json()


def _step(view: dict, number: int) -> dict:
    """One step of the inspect view."""
    return next(step for step in view["steps"] if step["step"] == number)


def test_inspect_returns_the_whole_sequence_with_step_states(
    db_session: Session, app: FastAPI
) -> None:
    """Inspect: three steps with recipient data; held steps are editable, a sent step is not."""
    campaign, client = _paused(db_session, app)
    view = _inspect(client, campaign, db_session)
    assert [step["step"] for step in view["steps"]] == [1, 2, 3]
    assert view["recipient_address"]
    assert view["campaign_status"] == "paused"
    assert all(step["editable"] and step["status"] == "held" for step in view["steps"])
    # One email already went out: it must be read-only and carry its sent time.
    sent = db_session.get(OutreachMessage, _step(view, 1)["message_id"])
    sent.status = OutreachMessageStatus.SENT
    sent.scheduled_for = now()
    sent.sent_at = now()
    db_session.flush()
    first = _step(_inspect(client, campaign, db_session), 1)
    assert (first["editable"], first["status"]) == (False, "sent")
    assert first["sent_at"] is not None


def test_saving_sections_rebuilds_the_email_and_requires_admin_approval(
    db_session: Session, app: FastAPI
) -> None:
    """Edit an AI section of a held step: text rebuilt, campaign pending approval, others kept."""
    campaign, client = _paused(db_session, app)
    view = _inspect(client, campaign, db_session)
    step2 = _step(view, 2)
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{step2['message_id']}/sections",
        json={"ai_sections": {"opening": "A better opening"}},
    )
    assert response.status_code == 200
    updated = response.json()
    assert updated["campaign_status"] == CampaignStatus.PENDING_ADMIN_APPROVAL.value
    assert "A better opening" in _step(updated, 2)["email"]["body"]
    assert _step(updated, 3)["email"]["body"] == _step(view, 3)["email"]["body"]


def test_an_edit_that_changes_nothing_leaves_the_campaign_paused(
    db_session: Session, app: FastAPI
) -> None:
    """Saving the same text again: no approval is demanded."""
    campaign, client = _paused(db_session, app)
    view = _inspect(client, campaign, db_session)
    step1 = _step(view, 1)
    same = step1["email"]["ai_sections"]
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{step1['message_id']}/sections",
        json={"ai_sections": same},
    )
    assert response.status_code == 200
    assert response.json()["campaign_status"] == "paused"


def test_a_sent_step_cannot_be_edited(db_session: Session, app: FastAPI) -> None:
    """A sent email is history: the edit is refused with 409 and the campaign is unchanged."""
    campaign, client = _paused(db_session, app)
    step1 = _step(_inspect(client, campaign, db_session), 1)
    pretend_sent = db_session.get(OutreachMessage, step1["message_id"])
    pretend_sent.status = OutreachMessageStatus.SENT
    pretend_sent.scheduled_for = pretend_sent.sent_at = now()
    db_session.flush()
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{step1['message_id']}/sections",
        json={"ai_sections": {"opening": "Too late"}},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "message_not_editable"


def test_a_fixed_section_is_refused(db_session: Session, app: FastAPI) -> None:
    """Only AI sections can change: a fixed section such as the signature gives 422."""
    campaign, client = _paused(db_session, app)
    step1 = _step(_inspect(client, campaign, db_session), 1)
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{step1['message_id']}/sections",
        json={"ai_sections": {"signature": "Hacked"}},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "section_not_editable"


def test_ai_assist_suggests_without_saving(db_session: Session, app: FastAPI) -> None:
    """AI refine returns suggestions and leaves both the text and the campaign status alone."""
    campaign, client = _paused(db_session, app)
    view = _inspect(client, campaign, db_session)
    step1 = _step(view, 1)
    response = client.post(
        f"/campaigns/{campaign.id}/messages/{step1['message_id']}/ai-assist",
        json={"instruction": "shorter", "target_fields": ["opening"]},
    )
    assert response.status_code == 200
    assert "opening" in response.json()["suggested_sections"]
    after = _inspect(client, campaign, db_session)
    assert after["campaign_status"] == "paused"
    assert _step(after, 1)["email"]["body"] == step1["email"]["body"]


def test_a_running_campaign_cannot_be_edited(db_session: Session, app: FastAPI) -> None:
    """Edits need a pause first: on a running campaign the edit is refused with 409."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, db_session.get(User, campaign.owner_id))
    client.post(f"/campaigns/{campaign.id}/start")
    view = _inspect(client, campaign, db_session)
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{_step(view, 1)['message_id']}/sections",
        json={"ai_sections": {"opening": "Nope"}},
    )
    assert response.status_code == 409


def test_an_admin_may_inspect_but_not_edit(db_session: Session, app: FastAPI) -> None:
    """Admins are read-only here: inspect works, saving and AI assist give 403."""
    campaign, owner_client = _paused(db_session, app)
    view = _inspect(owner_client, campaign, db_session)
    message_id = _step(view, 1)["message_id"]
    admin_client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    assert (
        admin_client.get(f"/campaigns/{campaign.id}/messages/{message_id}/inspect").status_code
        == 200
    )
    patch = admin_client.patch(
        f"/campaigns/{campaign.id}/messages/{message_id}/sections",
        json={"ai_sections": {"opening": "x"}},
    )
    assist = admin_client.post(
        f"/campaigns/{campaign.id}/messages/{message_id}/ai-assist",
        json={"instruction": "x", "target_fields": ["opening"]},
    )
    assert (patch.status_code, assist.status_code) == (403, 403)
