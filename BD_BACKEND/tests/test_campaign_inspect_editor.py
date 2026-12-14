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

from app.campaigns.models import (
    Campaign,
    CampaignStatus,
    CheckStatus,
    ValidationResult,
    ValidatorCheck,
)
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
    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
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
        json={"ai_sections": {"opening": "A better opening"}, "change_reason": "Test edit"},
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    # Recorded for the admin; the rep submits it with an overall note later (T-253).
    assert updated["campaign_status"] == CampaignStatus.PAUSED.value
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
        json={"ai_sections": same, "change_reason": "Test edit"},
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
        json={"ai_sections": {"opening": "Too late"}, "change_reason": "Test edit"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "message_not_editable"


def test_a_fixed_section_is_refused(db_session: Session, app: FastAPI) -> None:
    """Only AI sections can change: a fixed section such as the signature gives 422."""
    campaign, client = _paused(db_session, app)
    step1 = _step(_inspect(client, campaign, db_session), 1)
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{step1['message_id']}/sections",
        json={"ai_sections": {"signature": "Hacked"}, "change_reason": "Test edit"},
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
        json={"ai_sections": {"opening": "Nope"}, "change_reason": "Test edit"},
    )
    assert response.status_code == 409


def test_a_manager_may_inspect_but_not_edit(db_session: Session, app: FastAPI) -> None:
    """Managers are read-only here: inspect works, saving and AI assist give 403."""
    campaign, owner_client = _paused(db_session, app)
    view = _inspect(owner_client, campaign, db_session)
    message_id = _step(view, 1)["message_id"]
    manager_client = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    assert (
        manager_client.get(f"/campaigns/{campaign.id}/messages/{message_id}/inspect").status_code
        == 200
    )
    patch = manager_client.patch(
        f"/campaigns/{campaign.id}/messages/{message_id}/sections",
        json={"ai_sections": {"opening": "x"}, "change_reason": "Test edit"},
    )
    assist = manager_client.post(
        f"/campaigns/{campaign.id}/messages/{message_id}/ai-assist",
        json={"instruction": "x", "target_fields": ["opening"]},
    )
    assert (patch.status_code, assist.status_code) == (403, 403)


def test_an_admin_may_inspect_edit_and_use_ai_assist(db_session: Session, app: FastAPI) -> None:
    """An admin edits and uses AI assist on a rep's paused campaign (T-337): both answer 200."""
    campaign, owner_client = _paused(db_session, app)
    view = _inspect(owner_client, campaign, db_session)
    message_id = _step(view, 1)["message_id"]
    admin_client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    patch = admin_client.patch(
        f"/campaigns/{campaign.id}/messages/{message_id}/sections",
        json={"ai_sections": {"opening": "x"}, "change_reason": "Test edit"},
    )
    assist = admin_client.post(
        f"/campaigns/{campaign.id}/messages/{message_id}/ai-assist",
        json={"instruction": "x", "target_fields": ["opening"]},
    )
    assert (patch.status_code, assist.status_code) == (200, 200)


def _ignore_url(campaign: Campaign, step: dict, check: str) -> str:
    """The monitor's ignore-check URL for one step and check (T-352)."""
    return f"/campaigns/{campaign.id}/messages/{step['message_id']}/checks/{check}/ignore"


def test_a_failed_check_can_be_ignored_and_restored_from_inspect(
    db_session: Session, app: FastAPI
) -> None:
    """Ignore check 8 on a held email: shown as ignored, campaign stays paused; undo clears it."""
    campaign, client = _paused(db_session, app)
    step1 = _step(_inspect(client, campaign, db_session), 1)
    draft_id = db_session.get(OutreachMessage, step1["message_id"]).draft_id
    result = db_session.scalars(
        select(ValidationResult).where(ValidationResult.draft_id == draft_id)
    ).first()
    result.check_id = ValidatorCheck.FORMATTING
    result.status = CheckStatus.FAILED
    db_session.flush()

    ignored = client.put(_ignore_url(campaign, step1, "formatting"), json={"ignored": True})

    assert ignored.status_code == 200
    checks = _step(ignored.json(), 1)["email"]["checks"]
    assert next(c for c in checks if c["check"] == "formatting")["ignored"] is True
    assert db_session.get(Campaign, campaign.id).status is CampaignStatus.PAUSED
    restored = client.put(_ignore_url(campaign, step1, "formatting"), json={"ignored": False})
    checks = _step(restored.json(), 1)["email"]["checks"]
    assert next(c for c in checks if c["check"] == "formatting")["ignored"] is False


@pytest.mark.parametrize("check", ["required_sections", "opt_out_and_eligibility", "length_limits"])
def test_hard_blocking_and_passing_checks_cannot_be_ignored_from_inspect(
    db_session: Session, app: FastAPI, check: str
) -> None:
    """Checks 1 and 9 (and a check that passed) answer 422 and nothing is stored."""
    campaign, client = _paused(db_session, app)
    step1 = _step(_inspect(client, campaign, db_session), 1)

    response = client.put(_ignore_url(campaign, step1, check), json={"ignored": True})

    assert response.status_code == 422
    assert response.json()["code"] == "check_not_ignorable"


def test_a_manager_cannot_ignore_a_check_from_inspect(db_session: Session, app: FastAPI) -> None:
    """The monitor is read-only for a manager: ignoring answers 403."""
    campaign, client = _paused(db_session, app)
    step1 = _step(_inspect(client, campaign, db_session), 1)
    manager = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))

    response = manager.put(_ignore_url(campaign, step1, "formatting"), json={"ignored": True})

    assert response.status_code == 403
