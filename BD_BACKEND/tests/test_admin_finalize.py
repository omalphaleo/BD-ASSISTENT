"""Tests of the admin's one-step finalize of their own pause changes (T-368).

Needed because an admin who pauses and edits a campaign must not go through the rep's
submit-then-approve loop: one call re-runs the nine checks, approves every item and the session,
audits it and unlocks Resume, while a rep's changes can never be waved through that way. Reuses
the fixtures and helpers of test_pause_governance (real cookies, fake drafting engine, synthetic
data).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_pause_governance import (
    _admin,
    _edit,
    _message,
    _paused,
    _review,
    _submit,
)
from test_pause_governance import app as _app_fixture

from app.audit.models import AuditLog
from app.campaigns.models import Campaign, DraftValidationStatus
from app.campaigns.pause_models import (
    CampaignPauseChange,
    CampaignPauseSession,
    PauseChangeStatus,
    PauseSessionStatus,
)
from app.outreach import campaign_changes

# Resume picks a slot inside the sending window, so the clock must not be the real one.
pytestmark = pytest.mark.usefixtures("just_before_a_slot")

# The shared fixture (rolled-back session, fake drafting engine) under the name pytest looks up.
app = _app_fixture


def _admin_edited(db: Session, app: FastAPI) -> tuple[Campaign, TestClient, TestClient]:
    """A paused campaign whose second and third emails an admin edited; (campaign, rep, admin)."""
    campaign, rep = _paused(db, app)
    admin = _admin(db, app)
    _edit(admin, campaign, _message(db, campaign, 2), reason="Admin fix A")
    _edit(admin, campaign, _message(db, campaign, 3), reason="Admin fix B")
    return campaign, rep, admin


def _finalize(client: TestClient, campaign: Campaign, **body: object) -> object:
    """POST the one-step finalize."""
    return client.post(f"/campaigns/{campaign.id}/pause-review/admin-finalize", json=body or None)


def test_an_admins_own_edits_are_an_admin_flow_without_a_submit_button(
    db_session: Session, app: FastAPI
) -> None:
    """The admin sees admin_flow and can_admin_finalize; nobody is offered Submit."""
    campaign, rep, admin = _admin_edited(db_session, app)
    review = _review(admin, campaign)
    assert review["admin_flow"] is True and review["can_admin_finalize"] is True
    assert review["can_submit"] is False and review["can_approve"] is False
    assert [c["status"] for c in review["changes"]] == ["pending", "pending"]
    # The owning rep views the same pause as a plain paused campaign: no admin controls.
    rep_review = _review(rep, campaign)
    assert rep_review["can_admin_finalize"] is False and rep_review["admin_flow"] is False


def test_finalize_approves_everything_in_one_call_and_unlocks_resume(
    db_session: Session, app: FastAPI
) -> None:
    """One call: campaign stays paused, items and session approved by the admin, Resume works."""
    campaign, rep, admin = _admin_edited(db_session, app)
    response = _finalize(admin, campaign, overall_change_note="Cleaned up both follow-ups")
    assert (response.status_code, response.json()) == (200, {"status": "paused"})
    # Never went through pending_admin_approval.
    assert db_session.get(Campaign, campaign.id).status.value == "paused"
    session = db_session.scalars(select(CampaignPauseSession)).one()
    assert session.status is PauseSessionStatus.APPROVED and session.closed_at is not None
    assert session.overall_change_note == "Cleaned up both follow-ups"
    rows = db_session.scalars(select(CampaignPauseChange)).all()
    assert {r.status for r in rows} == {PauseChangeStatus.APPROVED}
    assert all(r.reviewed_by_id is not None and r.reviewed_at is not None for r in rows)

    review = _review(admin, campaign)
    assert [c["status"] for c in review["changes"]] == ["approved", "approved"]
    assert review["can_admin_finalize"] is False and review["admin_flow"] is False
    assert rep.post(f"/campaigns/{campaign.id}/resume").json()["status"] == "running"


def test_finalize_re_runs_the_checks_and_refuses_a_failing_email(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing check: 422 draft_validation_failed and nothing is approved."""
    campaign, _, admin = _admin_edited(db_session, app)
    monkeypatch.setattr(
        campaign_changes.review,
        "revalidate_unsent_draft",
        lambda *args, **kwargs: DraftValidationStatus.FAILED,
    )
    refused = _finalize(admin, campaign)
    assert (refused.status_code, refused.json()["code"]) == (422, "draft_validation_failed")
    assert refused.json()["failing_drafts"] == 2
    assert {c["status"] for c in _review(admin, campaign)["changes"]} == {"pending"}
    assert db_session.scalars(select(CampaignPauseSession)).one().status is (
        PauseSessionStatus.OPEN
    )


def test_finalize_is_admin_only(db_session: Session, app: FastAPI) -> None:
    """A rep gets 403 even on their own campaign."""
    campaign, rep, admin = _admin_edited(db_session, app)
    assert _finalize(rep, campaign).status_code == 403
    assert _finalize(admin, campaign).status_code == 200


def test_finalize_refuses_changes_a_rep_made(db_session: Session, app: FastAPI) -> None:
    """A rep's unsubmitted edit must be submitted and reviewed: 409 rep_changes_need_review."""
    campaign, rep = _paused(db_session, app)
    _edit(rep, campaign, _message(db_session, campaign, 2), reason="Rep fix")
    admin = _admin(db_session, app)
    review = _review(admin, campaign)
    assert review["admin_flow"] is False and review["can_admin_finalize"] is False
    refused = _finalize(admin, campaign)
    assert (refused.status_code, refused.json()["code"]) == (409, "rep_changes_need_review")
    assert {c["status"] for c in _review(admin, campaign)["changes"]} == {"pending"}


def test_finalize_needs_something_to_finalize_and_a_paused_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """Nothing edited: 409 no_changes_to_submit; a submitted (pending) campaign: 409."""
    campaign, rep = _paused(db_session, app)
    admin = _admin(db_session, app)
    assert _finalize(admin, campaign).json()["code"] == "no_changes_to_submit"
    _edit(rep, campaign, _message(db_session, campaign, 2), reason="Rep fix")
    assert _submit(rep, campaign).status_code == 200
    assert _finalize(admin, campaign).json()["code"] == "campaign_state"


def test_the_reps_two_step_flow_still_works_and_splits_pending_from_approved(
    db_session: Session, app: FastAPI
) -> None:
    """Rep submits two edits; the admin approves one: one pending, one approved, still waiting."""
    campaign, rep = _paused(db_session, app)
    _edit(rep, campaign, _message(db_session, campaign, 2), reason="Fix A")
    _edit(rep, campaign, _message(db_session, campaign, 3), reason="Fix B")
    assert _submit(rep, campaign).status_code == 200
    admin = _admin(db_session, app)
    review = _review(admin, campaign)
    assert review["admin_flow"] is False and review["can_submit"] is False
    assert review["can_approve"] is True  # per-item decisions are kept for a rep's submission
    first = review["changes"][0]
    admin.post(f"/campaigns/{campaign.id}/pause-review/changes/{first['id']}/approve")
    statuses = [c["status"] for c in _review(admin, campaign)["changes"]]
    assert sorted(statuses) == ["approved", "pending"]


def test_finalize_is_audited_without_the_note_text(db_session: Session, app: FastAPI) -> None:
    """The audit row holds counts only, never the overall note or the reasons."""
    campaign, _, admin = _admin_edited(db_session, app)
    _finalize(admin, campaign, overall_change_note="SECRET note")
    row = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "campaign.changes_self_approved")
    ).one()
    assert row.summary == {"changes": 2, "note_chars": len("SECRET note")}
    assert "SECRET" not in str(row.summary)
