"""Tests of mid-campaign pause governance: reasons, diffs, submit, approve and reject (T-253).

Needed because a paused campaign's edits and removals must be explained, shown to an admin as a
before/after of only what changed, and approved before sending can resume; these rules have to
hold on a real PostgreSQL, not only in the screen. Users and campaigns are synthetic, sessions are
real cookies and the drafting engine is the deterministic fake, so no real AI is called.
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

from app.audit.models import AuditLog
from app.campaigns.models import Campaign, DraftValidationStatus
from app.campaigns.pause_models import CampaignPauseSession, PauseSessionStatus
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.notifications.models import Notification, NotificationType
from app.outreach import campaign_changes
from app.outreach.control_api import get_monitor_engine
from app.outreach.models import OutreachMessage

# Resume picks a slot inside the sending window, so the clock must not be the real one.
pytestmark = pytest.mark.usefixtures("just_before_a_slot")

NEW_OPENING = "A sharper opening line."


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session and the fake drafting engine."""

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


def _running(db: Session, app: FastAPI) -> tuple[Campaign, TestClient]:
    """A started campaign (one lead, three emails) and the owning rep's client."""
    campaign = make_startable_campaign(db)
    client = _client(db, app, db.get(User, campaign.owner_id))
    assert client.post(f"/campaigns/{campaign.id}/start").status_code == 200
    return campaign, client


def _paused(db: Session, app: FastAPI) -> tuple[Campaign, TestClient]:
    """A started, then paused campaign with a pause reason, and the owner's client."""
    campaign, client = _running(db, app)
    paused = client.post(
        f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Wrong offer in the emails"}
    )
    assert paused.status_code == 200
    return campaign, client


def _admin(db: Session, app: FastAPI) -> TestClient:
    """A client signed in as a new admin."""
    return _client(db, app, make_user(db, role=UserRole.ADMIN))


def _message(db: Session, campaign: Campaign, step: int) -> OutreachMessage:
    """The queue row of the given step (1 to 3) of the campaign's single lead."""
    rows = db.scalars(
        select(OutreachMessage)
        .where(OutreachMessage.campaign_id == campaign.id)
        .order_by(OutreachMessage.created_at, OutreachMessage.id)
    ).all()
    return rows[step - 1]


def _edit(
    client: TestClient, campaign: Campaign, message: OutreachMessage, reason: str | None = "Typo"
) -> object:
    """PATCH the `opening` section of one held email; a None reason leaves the field out."""
    body: dict[str, object] = {"ai_sections": {"opening": NEW_OPENING}}
    if reason is not None:
        body["change_reason"] = reason
    return client.patch(f"/campaigns/{campaign.id}/messages/{message.id}/sections", json=body)


def _review(client: TestClient, campaign: Campaign, **params: object) -> dict:
    """The pause review as JSON."""
    response = client.get(f"/campaigns/{campaign.id}/pause-review", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _submit(client: TestClient, campaign: Campaign, note: str = "Fixed the opening") -> object:
    """POST the overall change note."""
    return client.post(
        f"/campaigns/{campaign.id}/pause-review/submit", json={"overall_change_note": note}
    )


def test_pause_needs_a_reason_and_stores_it(db_session: Session, app: FastAPI) -> None:
    """A blank or missing pause reason is 422 and the campaign keeps running; a real one is kept."""
    campaign, client = _running(db_session, app)
    for body in ({}, {"pause_reason": "   "}):
        assert client.post(f"/campaigns/{campaign.id}/pause", json=body).status_code == 422
    assert db_session.get(Campaign, campaign.id).status.value == "running"

    assert (
        client.post(
            f"/campaigns/{campaign.id}/pause", json={"pause_reason": "  Wrong offer  "}
        ).status_code
        == 200
    )
    session = db_session.scalars(select(CampaignPauseSession)).one()
    assert session.pause_reason == "Wrong offer"  # trimmed
    assert session.paused_by_id == campaign.owner_id
    assert session.paused_at is not None and session.status is PauseSessionStatus.OPEN


def test_the_pause_audit_event_holds_no_reason_text(db_session: Session, app: FastAPI) -> None:
    """The audit row of a pause records the reason's length only, never the text."""
    _paused(db_session, app)
    row = db_session.scalars(select(AuditLog).where(AuditLog.action == "campaign.paused")).one()
    assert "Wrong offer" not in str(row.summary)
    assert row.summary["reason_chars"] == len("Wrong offer in the emails")


def test_an_edit_without_a_reason_is_refused_and_changes_nothing(
    db_session: Session, app: FastAPI
) -> None:
    """Missing or blank change_reason: 422, the email text and the review are untouched."""
    campaign, client = _paused(db_session, app)
    target = _message(db_session, campaign, 2)
    assert _edit(client, campaign, target, reason=None).status_code == 422
    assert _edit(client, campaign, target, reason="  ").status_code == 422
    assert _review(client, campaign)["changes"] == []


def test_an_edit_is_tracked_as_a_before_after_of_only_the_changed_section(
    db_session: Session, app: FastAPI
) -> None:
    """One edited section: the review lists that email only, with that section's before/after."""
    campaign, client = _paused(db_session, app)
    target = _message(db_session, campaign, 2)
    assert _edit(client, campaign, target).status_code == 200

    review = _review(client, campaign)
    (change,) = review["changes"]
    assert (change["kind"], change["step"], change["change_reason"]) == ("email_edit", 2, "Typo")
    assert change["message_id"] == str(target.id)  # lets the screen open the editor
    assert "@" in change["recipient_address"]  # shown beside the name
    (section,) = change["sections"]  # untouched sections are not listed
    assert section["name"] == "opening" and section["after"] == NEW_OPENING
    assert section["before"] and section["before"] != NEW_OPENING
    assert review["session"]["pause_reason"] == "Wrong offer in the emails"
    assert review["campaign_status"] == "paused"  # not submitted yet
    assert review["can_submit"] is True


def test_a_second_edit_keeps_the_first_baseline_and_the_latest_reason(
    db_session: Session, app: FastAPI
) -> None:
    """Editing the same email twice shows the net change from the pre-pause text."""
    campaign, client = _paused(db_session, app)
    target = _message(db_session, campaign, 2)
    _edit(client, campaign, target, reason="first")
    before = _review(client, campaign)["changes"][0]["sections"][0]["before"]
    client.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}/sections",
        json={"ai_sections": {"opening": "Even better"}, "change_reason": "second"},
    )
    (change,) = _review(client, campaign)["changes"]
    assert change["sections"][0]["before"] == before
    assert change["sections"][0]["after"] == "Even better"
    assert change["change_reason"] == "second"


def test_editing_back_to_the_original_drops_the_change(db_session: Session, app: FastAPI) -> None:
    """An edit reverted to the baseline leaves nothing to approve and nothing to submit."""
    campaign, client = _paused(db_session, app)
    target = _message(db_session, campaign, 2)
    _edit(client, campaign, target)
    before = _review(client, campaign)["changes"][0]["sections"][0]["before"]
    client.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}/sections",
        json={"ai_sections": {"opening": before}, "change_reason": "undo"},
    )
    review = _review(client, campaign)
    assert review["changes"] == [] and review["can_submit"] is False
    assert _submit(client, campaign).status_code == 409


def test_removing_a_lead_needs_a_reason_and_is_audited_for_the_admin(
    db_session: Session, app: FastAPI
) -> None:
    """Removal without a reason is 422 and deletes nothing; with one it shows in the review."""
    campaign, client = _paused(db_session, app)
    target = _message(db_session, campaign, 1)
    url = f"/campaigns/{campaign.id}/messages/{target.id}/remove-lead"
    assert client.post(url, json={}).status_code == 422
    assert client.post(url, json={"change_reason": " "}).status_code == 422
    assert db_session.get(OutreachMessage, target.id) is not None

    assert client.post(url, json={"change_reason": "Asked us to stop"}).status_code == 200
    review = _review(client, campaign)
    (change,) = review["changes"]
    assert change["kind"] == "lead_removed"
    assert change["removed_steps"] == [1, 2, 3]
    assert change["change_reason"] == "Asked us to stop"
    assert change["lead_label"]  # the name survives the delete
    assert change["message_id"] is None  # the emails are gone
    assert "@" in change["recipient_address"]  # the person still exists


def test_removing_a_lead_replaces_its_earlier_edit_rows(db_session: Session, app: FastAPI) -> None:
    """Edit then remove the same lead: only the removal remains as the net change."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    target = _message(db_session, campaign, 1)
    client.post(
        f"/campaigns/{campaign.id}/messages/{target.id}/remove-lead",
        json={"change_reason": "Wrong person"},
    )
    kinds = [change["kind"] for change in _review(client, campaign)["changes"]]
    assert kinds == ["lead_removed"]


def test_resume_without_any_change_keeps_the_plain_flow(db_session: Session, app: FastAPI) -> None:
    """No edit or removal while paused: resume works at once and the session closes."""
    campaign, client = _paused(db_session, app)
    assert client.post(f"/campaigns/{campaign.id}/resume").status_code == 200
    session = db_session.scalars(select(CampaignPauseSession)).one()
    assert session.status is PauseSessionStatus.NO_CHANGES and session.closed_at is not None


def test_resume_is_blocked_while_changes_are_not_approved(
    db_session: Session, app: FastAPI
) -> None:
    """Recorded but unsubmitted changes block resume with changes_not_approved."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    blocked = client.post(f"/campaigns/{campaign.id}/resume")
    assert (blocked.status_code, blocked.json()["code"]) == (409, "changes_not_approved")


def test_submit_needs_a_note_and_at_least_one_change(db_session: Session, app: FastAPI) -> None:
    """Blank note: 422. Nothing changed: 409. With a change and a note: pending approval."""
    campaign, client = _paused(db_session, app)
    assert _submit(client, campaign).status_code == 409  # no changes yet
    _edit(client, campaign, _message(db_session, campaign, 2))
    assert _submit(client, campaign, note="  ").status_code == 422
    sent = _submit(client, campaign)
    assert (sent.status_code, sent.json()["status"]) == (200, "pending_admin_approval")
    review = _review(client, campaign)
    assert review["session"]["overall_change_note"] == "Fixed the opening"
    assert review["can_submit"] is False


def test_submitting_alerts_every_admin_in_app(db_session: Session, app: FastAPI) -> None:
    """Admins get a bell alert (no email until M6); the alert holds no note text."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _submit(client, campaign)
    alerts = db_session.scalars(
        select(Notification).where(Notification.type == NotificationType.CHANGES_SUBMITTED)
    ).all()
    assert admin.id in {alert.user_id for alert in alerts}
    assert all("opening" not in alert.title.lower() for alert in alerts)


def test_a_new_edit_after_submitting_reopens_the_session(db_session: Session, app: FastAPI) -> None:
    """Editing while waiting for approval withdraws the submission (the admin saw old text)."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _submit(client, campaign)
    assert _edit(client, campaign, _message(db_session, campaign, 3)).status_code == 200
    review = _review(client, campaign)
    assert review["campaign_status"] == "paused" and review["session"]["status"] == "open"


def test_an_admin_never_sees_a_reps_unsubmitted_draft(db_session: Session, app: FastAPI) -> None:
    """Draft edits: the rep sees and may submit them; an admin sees none and gets no submit."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    rep_review = _review(client, campaign)
    assert len(rep_review["changes"]) == 1 and rep_review["can_submit"] is True
    admin_review = _review(_admin(db_session, app), campaign)
    assert admin_review["changes"] == [] and admin_review["can_submit"] is False


def test_an_admin_sees_the_edits_once_the_rep_submits(db_session: Session, app: FastAPI) -> None:
    """Submitted edits: after "Submit All" the admin gets the item and the decision buttons."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    assert _submit(client, campaign).status_code == 200
    admin_review = _review(_admin(db_session, app), campaign)
    assert len(admin_review["changes"]) == 1
    assert admin_review["can_approve"] is True and admin_review["can_submit"] is False


def test_approved_changes_survive_a_later_pause_session(db_session: Session, app: FastAPI) -> None:
    """History: a rep's approved edit stays listed for rep and admin after a later session."""
    campaign, rep = _paused(db_session, app)
    admin = _admin(db_session, app)
    _edit(rep, campaign, _message(db_session, campaign, 2), reason="Rep fix")
    assert _submit(rep, campaign).status_code == 200
    assert admin.post(f"/campaigns/{campaign.id}/approve-changes").status_code == 200
    assert rep.post(f"/campaigns/{campaign.id}/resume").status_code == 200
    # The admin pauses again and finalizes their own edit: a second session.
    assert (
        admin.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Again"}).status_code
        == 200
    )
    _edit(admin, campaign, _message(db_session, campaign, 3), reason="Admin fix")
    finalized = admin.post(
        f"/campaigns/{campaign.id}/pause-review/admin-finalize",
        json={"overall_change_note": "Admin cleanup"},
    )
    assert finalized.status_code == 200
    for who in (rep, admin):
        changes = _review(who, campaign)["changes"]
        assert [c["status"] for c in changes] == ["approved", "approved"]
        assert [c["step"] for c in changes] == [2, 3]


def test_only_an_admin_decides_and_the_rep_never_approves(
    db_session: Session, app: FastAPI
) -> None:
    """Role matrix for decisions: the owning rep and another rep get 403 on approve and reject."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _submit(client, campaign)
    other_rep = _client(db_session, app, make_user(db_session, role=UserRole.REP))
    for who in (client, other_rep):
        assert who.post(f"/campaigns/{campaign.id}/approve-changes").status_code == 403
        assert (
            who.post(
                f"/campaigns/{campaign.id}/reject-changes", json={"admin_feedback": "no"}
            ).status_code
            == 403
        )


def test_admin_approval_returns_to_paused_and_the_rep_resumes_explicitly(
    db_session: Session, app: FastAPI
) -> None:
    """Approve: paused (not running), session approved, rep notified; the rep then resumes."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _submit(client, campaign)
    admin = _admin(db_session, app)

    approved = admin.post(
        f"/campaigns/{campaign.id}/approve-changes", json={"admin_feedback": "Looks good"}
    )
    assert (approved.status_code, approved.json()) == (200, {"status": "paused"})
    session = db_session.scalars(select(CampaignPauseSession)).one()
    assert session.status is PauseSessionStatus.APPROVED and session.admin_feedback == "Looks good"
    assert session.reviewed_by_id is not None and session.closed_at is not None
    note = db_session.scalars(
        select(Notification).where(Notification.type == NotificationType.CHANGES_DECIDED)
    ).one()
    assert note.user_id == campaign.owner_id
    # The rep sees the decision as a banner source.
    assert _review(client, campaign)["session"]["admin_feedback"] == "Looks good"

    resumed = client.post(f"/campaigns/{campaign.id}/resume")
    assert (resumed.status_code, resumed.json()["status"]) == (200, "running")


def test_approval_re_runs_the_checks_on_every_edited_email(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approve calls the nine-check re-validation once per edited email (D-086)."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _edit(client, campaign, _message(db_session, campaign, 3))
    _submit(client, campaign)
    calls: list[object] = []

    def fake_revalidate(db: Session, actor: User, draft_id: object, engine: object) -> object:
        calls.append(draft_id)
        return DraftValidationStatus.PASSED

    monkeypatch.setattr(campaign_changes.review, "revalidate_unsent_draft", fake_revalidate)
    assert (
        _admin(db_session, app).post(f"/campaigns/{campaign.id}/approve-changes").status_code == 200
    )
    assert len(calls) == 2


def test_approval_is_refused_while_an_edited_email_fails_the_checks(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing re-validation: 422 draft_validation_failed, still pending, nothing approved."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _submit(client, campaign)
    monkeypatch.setattr(
        campaign_changes.review,
        "revalidate_unsent_draft",
        lambda *args, **kwargs: DraftValidationStatus.FAILED,
    )
    refused = _admin(db_session, app).post(f"/campaigns/{campaign.id}/approve-changes")
    assert (refused.status_code, refused.json()["code"]) == (422, "draft_validation_failed")
    assert refused.json()["failing_drafts"] == 1
    assert db_session.get(Campaign, campaign.id).status.value == "pending_admin_approval"
    assert db_session.scalars(select(CampaignPauseSession)).one().status is (
        PauseSessionStatus.SUBMITTED
    )


def test_rejection_keeps_the_campaign_paused_with_feedback_and_allows_resubmit(
    db_session: Session, app: FastAPI
) -> None:
    """Reject needs feedback; the rep sees it, resume stays blocked, resubmitting works."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _submit(client, campaign)
    admin = _admin(db_session, app)
    url = f"/campaigns/{campaign.id}/reject-changes"
    assert admin.post(url, json={"admin_feedback": " "}).status_code == 422

    rejected = admin.post(url, json={"admin_feedback": "Opening is off-brand"})
    assert (rejected.status_code, rejected.json()) == (200, {"status": "paused"})
    review = _review(client, campaign)
    assert review["session"]["status"] == "rejected"
    assert review["session"]["admin_feedback"] == "Opening is off-brand"
    assert review["can_submit"] is True  # the rep may adjust and resubmit
    assert client.post(f"/campaigns/{campaign.id}/resume").json()["code"] == "changes_not_approved"
    assert _submit(client, campaign, note="Reworded").status_code == 200
    assert _review(client, campaign)["session"]["admin_feedback"] is None  # fresh decision


def test_approve_and_reject_need_a_submitted_session(db_session: Session, app: FastAPI) -> None:
    """An admin acting on a campaign with nothing submitted gets 409 campaign_state."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    admin = _admin(db_session, app)
    assert admin.post(f"/campaigns/{campaign.id}/approve-changes").json()["code"] == (
        "campaign_state"
    )
    reject = admin.post(f"/campaigns/{campaign.id}/reject-changes", json={"admin_feedback": "no"})
    assert reject.json()["code"] == "campaign_state"


def test_decisions_are_audited_without_note_text(db_session: Session, app: FastAPI) -> None:
    """Submit, approve and reject write audit rows holding counts, never the notes."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    _submit(client, campaign, note="SECRET-NOTE")
    _admin(db_session, app).post(
        f"/campaigns/{campaign.id}/reject-changes", json={"admin_feedback": "SECRET-FEEDBACK"}
    )
    rows = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action.in_(["campaign.changes_submitted", "campaign.changes_rejected"])
        )
    ).all()
    assert {row.action for row in rows} == {
        "campaign.changes_submitted",
        "campaign.changes_rejected",
    }
    assert all("SECRET" not in str(row.summary) for row in rows)


def test_the_review_can_list_the_untouched_emails_on_request(
    db_session: Session, app: FastAPI
) -> None:
    """By default only changed items; with include_unchanged the other held emails appear."""
    campaign, client = _paused(db_session, app)
    _edit(client, campaign, _message(db_session, campaign, 2))
    assert _review(client, campaign)["unchanged"] == []
    unchanged = _review(client, campaign, include_unchanged="true")["unchanged"]
    assert sorted(item["step"] for item in unchanged) == [1, 3]


def test_another_rep_cannot_read_the_review(db_session: Session, app: FastAPI) -> None:
    """Object-level access: a rep who does not own the campaign gets 404 on the review."""
    campaign, _ = _paused(db_session, app)
    other = _client(db_session, app, make_user(db_session))
    assert other.get(f"/campaigns/{campaign.id}/pause-review").status_code == 404
