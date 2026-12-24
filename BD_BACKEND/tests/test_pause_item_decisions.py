"""Tests of per-item admin decisions on a paused campaign's changes (T-367).

Needed because an admin must be able to approve one edited email or removed lead and send another
back, with the session resolving only when nothing is pending: all approved returns the campaign
to paused for the rep to resume, any rejected sends only those items back. Reuses the fixtures and
helpers of test_pause_governance (real cookies, fake drafting engine, synthetic data).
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
from app.campaigns.pause_models import CampaignPauseSession, PauseSessionStatus
from app.outreach import campaign_changes

# Resume picks a slot inside the sending window, so the clock must not be the real one.
pytestmark = pytest.mark.usefixtures("just_before_a_slot")

# The shared fixture (rolled-back session, fake drafting engine) under the name pytest looks up.
app = _app_fixture


def _two_edits_submitted(db: Session, app: FastAPI) -> tuple[Campaign, TestClient, list[dict]]:
    """A paused campaign with two edited emails already submitted; returns the review items."""
    campaign, client = _paused(db, app)
    _edit(client, campaign, _message(db, campaign, 2), reason="Fix A")
    _edit(client, campaign, _message(db, campaign, 3), reason="Fix B")
    assert _submit(client, campaign).status_code == 200
    return campaign, client, _review(client, campaign)["changes"]


def _item_url(campaign: Campaign, change: dict, verb: str) -> str:
    """The per-item decision URL."""
    return f"/campaigns/{campaign.id}/pause-review/changes/{change['id']}/{verb}"


def _edit_to(client: TestClient, campaign: Campaign, message_id: object, text: str) -> None:
    """Change the `opening` of one email to `text` (a text different from before is a real edit)."""
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{message_id}/sections",
        json={"ai_sections": {"opening": text}, "change_reason": "Edited again"},
    )
    assert response.status_code == 200, response.text


def _statuses(client: TestClient, campaign: Campaign) -> list[str]:
    """The item statuses of the review, oldest item first."""
    return [item["status"] for item in _review(client, campaign)["changes"]]


def test_items_start_pending(db_session: Session, app: FastAPI) -> None:
    """Every changed item is pending, without feedback, until an admin decides."""
    _, _, items = _two_edits_submitted(db_session, app)
    assert [i["status"] for i in items] == ["pending", "pending"]
    assert all(i["admin_feedback"] is None and i["reviewed_at"] is None for i in items)


def test_approving_one_item_keeps_the_campaign_waiting(db_session: Session, app: FastAPI) -> None:
    """One approval of two: that item approved, the other pending, the campaign still waiting."""
    campaign, client, items = _two_edits_submitted(db_session, app)
    response = _admin(db_session, app).post(_item_url(campaign, items[0], "approve"))
    assert (response.status_code, response.json()) == (200, {"status": "pending_admin_approval"})
    assert _statuses(client, campaign) == ["approved", "pending"]
    assert _review(client, campaign)["session"]["status"] == "submitted"


def test_approving_every_item_approves_the_session_and_resume_works(
    db_session: Session, app: FastAPI
) -> None:
    """The last approval returns the campaign to paused and the rep can resume."""
    campaign, client, items = _two_edits_submitted(db_session, app)
    admin = _admin(db_session, app)
    admin.post(_item_url(campaign, items[0], "approve"))
    assert admin.post(_item_url(campaign, items[1], "approve")).json() == {"status": "paused"}
    session = db_session.scalars(select(CampaignPauseSession)).one()
    assert session.status is PauseSessionStatus.APPROVED
    assert client.post(f"/campaigns/{campaign.id}/resume").json()["status"] == "running"


def test_rejecting_needs_feedback_and_the_rep_fixes_only_the_rejected_item(
    db_session: Session, app: FastAPI
) -> None:
    """Approve A, reject B: session rejected; editing B resets only B; approval closes it."""
    campaign, client, items = _two_edits_submitted(db_session, app)
    admin = _admin(db_session, app)
    blank = admin.post(_item_url(campaign, items[1], "reject"), json={"admin_feedback": " "})
    assert blank.status_code == 422
    admin.post(_item_url(campaign, items[0], "approve"))
    rejected = admin.post(
        _item_url(campaign, items[1], "reject"), json={"admin_feedback": "Too long"}
    )
    assert rejected.json() == {"status": "paused"}
    review = _review(client, campaign)
    assert review["session"]["status"] == "rejected"
    assert [i["status"] for i in review["changes"]] == ["approved", "rejected"]
    assert review["changes"][1]["admin_feedback"] == "Too long"
    assert review["can_submit"] is True and review["can_approve"] is False
    assert client.post(f"/campaigns/{campaign.id}/resume").json()["code"] == "changes_not_approved"

    # Only the rejected email is edited and resubmitted; the approved one stays approved.
    _edit_to(client, campaign, _message(db_session, campaign, 3).id, "A much shorter opening.")
    assert _statuses(client, campaign) == ["approved", "pending"]  # the edit reset only B
    assert _submit(client, campaign, note="Shortened B").status_code == 200
    again = _review(client, campaign)["changes"]
    assert [i["status"] for i in again] == ["approved", "pending"]
    assert admin.post(_item_url(campaign, again[1], "approve")).json() == {"status": "paused"}
    session = db_session.scalars(select(CampaignPauseSession)).one()
    assert session.status is PauseSessionStatus.APPROVED


def test_resubmitting_unchanged_offers_a_rejected_item_again(
    db_session: Session, app: FastAPI
) -> None:
    """A rejected item the rep resubmits unchanged becomes pending again for the admin."""
    campaign, client, items = _two_edits_submitted(db_session, app)
    admin = _admin(db_session, app)
    admin.post(_item_url(campaign, items[0], "approve"))
    admin.post(_item_url(campaign, items[1], "reject"), json={"admin_feedback": "Explain more"})
    assert _submit(client, campaign, note="Here is why").status_code == 200
    assert _statuses(client, campaign) == ["approved", "pending"]


def test_item_approval_re_runs_the_checks_and_refuses_a_failing_email(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing re-validation of one item: 422 and the item stays pending."""
    campaign, client, items = _two_edits_submitted(db_session, app)
    monkeypatch.setattr(
        campaign_changes.review,
        "revalidate_unsent_draft",
        lambda *args, **kwargs: DraftValidationStatus.FAILED,
    )
    refused = _admin(db_session, app).post(_item_url(campaign, items[0], "approve"))
    assert (refused.status_code, refused.json()["code"]) == (422, "draft_validation_failed")
    assert _statuses(client, campaign)[0] == "pending"


def test_item_decisions_are_admin_only_single_use_and_campaign_scoped(
    db_session: Session, app: FastAPI
) -> None:
    """The rep gets 403, a decided item 409, an unknown item 404."""
    campaign, client, items = _two_edits_submitted(db_session, app)
    assert client.post(_item_url(campaign, items[0], "approve")).status_code == 403
    admin = _admin(db_session, app)
    assert admin.post(_item_url(campaign, items[0], "approve")).status_code == 200
    assert admin.post(_item_url(campaign, items[0], "approve")).json()["code"] == "campaign_state"
    missing = {"id": "00000000-0000-0000-0000-000000000000"}
    assert admin.post(_item_url(campaign, missing, "approve")).json()["code"] == "change_not_found"


def test_item_decisions_are_audited_without_note_text(db_session: Session, app: FastAPI) -> None:
    """Item approve and reject write audit rows with ids and counts, never the feedback text."""
    campaign, _, items = _two_edits_submitted(db_session, app)
    admin = _admin(db_session, app)
    admin.post(_item_url(campaign, items[0], "approve"))
    admin.post(_item_url(campaign, items[1], "reject"), json={"admin_feedback": "SECRET feedback"})
    rows = db_session.scalars(
        select(AuditLog).where(AuditLog.action.like("campaign.change_item_%"))
    ).all()
    assert sorted(r.action for r in rows) == [
        "campaign.change_item_approved",
        "campaign.change_item_rejected",
    ]
    assert "SECRET" not in str([r.summary for r in rows])


def test_an_edit_resets_an_approved_item_to_pending(db_session: Session, app: FastAPI) -> None:
    """Editing an approved item again makes it undecided so the new text is reviewed."""
    campaign, client, items = _two_edits_submitted(db_session, app)
    admin = _admin(db_session, app)
    admin.post(_item_url(campaign, items[0], "approve"))
    admin.post(_item_url(campaign, items[1], "reject"), json={"admin_feedback": "Redo"})
    _edit_to(client, campaign, _message(db_session, campaign, 2).id, "Yet another opening.")
    assert _statuses(client, campaign) == ["pending", "rejected"]


def test_bulk_reject_marks_every_pending_item_rejected(db_session: Session, app: FastAPI) -> None:
    """Reject all: both items rejected with the feedback and the session rejected."""
    campaign, client, _ = _two_edits_submitted(db_session, app)
    _admin(db_session, app).post(
        f"/campaigns/{campaign.id}/reject-changes", json={"admin_feedback": "Start over"}
    )
    review = _review(client, campaign)
    assert [i["status"] for i in review["changes"]] == ["rejected", "rejected"]
    assert review["session"]["admin_feedback"] == "Start over"
