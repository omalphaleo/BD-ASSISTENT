"""Tests for the request-approval flow between the rep and the admin (T-222).

Needed because the admin is now the approver (D-090/D-091 changed): the owning rep requests,
the admin approves or sends it back with feedback, and only an approved campaign can start,
resume or send. Every rule is checked on the server, both logins read the same approval_state,
any change to an approved email or file takes the approval away, and the audit event of an
approval lists the attachment names and hashes. A scripted fake engine stands in for the drafting
engine; all data is synthetic.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import (
    FakeDraftingEngine,
    RecordingSequenceQueue,
    make_campaign,
    make_reviewable_sequence,
)
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.models import (
    Campaign,
    CampaignAttachment,
    CampaignLead,
    CampaignStatus,
    EmailSequence,
    SequenceStatus,
)
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.campaigns.signoff import clear_campaign_approvals
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.notifications.models import Notification, NotificationType

CAMPAIGNS_URL = "/campaigns"
SEQUENCES_URL = "/sequences"


@pytest.fixture
def engine() -> FakeDraftingEngine:
    """The scripted stand-in for the drafting engine, shared by the app and the test."""
    return FakeDraftingEngine()


@pytest.fixture
def app(db_session: Session, engine: FakeDraftingEngine) -> Iterator[FastAPI]:
    """The real app wired to the test's session, the fake engine and a recording queue."""
    queue = RecordingSequenceQueue()

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    real_app.dependency_overrides[get_regenerate_queue] = lambda: queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _admin(session: Session) -> User:
    """A synthetic admin."""
    return make_user(session, role=UserRole.ADMIN)


def _review_campaign(session: Session, rep: User, *, sequences: int = 1) -> Campaign:
    """A rep's campaign in review whose Ready leads nobody has asked the admin about yet."""
    campaign = make_campaign(session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    for _ in range(sequences):
        make_reviewable_sequence(session, campaign=campaign)
    return campaign


def _sequences(session: Session, campaign: Campaign) -> list[EmailSequence]:
    """The campaign's sequences in a stable order."""
    session.expire_all()
    return list(
        session.scalars(
            select(EmailSequence)
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(CampaignLead.campaign_id == campaign.id)
            .order_by(EmailSequence.id)
        )
    )


def _campaign(client: TestClient, campaign: Campaign) -> dict:
    """The campaign as one login reads it."""
    return client.get(f"{CAMPAIGNS_URL}/{campaign.id}").json()


def _lead_states(client: TestClient, campaign: Campaign, session: Session) -> list[str | None]:
    """The approval_state of every lead row, in the order of `_sequences` (table sorts by name)."""
    items = client.get(f"{CAMPAIGNS_URL}/{campaign.id}/leads").json()["items"]
    by_sequence = {item["sequence_id"]: item["approval_state"] for item in items}
    return [by_sequence[str(sequence.id)] for sequence in _sequences(session, campaign)]


def _audit(session: Session, action: str) -> list[AuditLog]:
    """The audit rows of one action."""
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def _request(client: TestClient, sequence: EmailSequence):
    """The rep's Request Approval call for one lead."""
    return client.post(f"{CAMPAIGNS_URL}/sequences/{sequence.id}/request-approval")


def _approve(client: TestClient, sequence: EmailSequence):
    """The admin's approval of one lead."""
    return client.post(f"{SEQUENCES_URL}/{sequence.id}/approve")


def _send_back(client: TestClient, sequence: EmailSequence, feedback: str = "Shorten it"):
    """The admin's rejection of one lead with feedback."""
    return client.post(f"{SEQUENCES_URL}/{sequence.id}/send-back", json={"feedback": feedback})


def _approved_lead(session: Session, app: FastAPI, rep: User) -> tuple[Campaign, EmailSequence]:
    """Run request and approve through the API so the lead is approved the real way."""
    campaign = _review_campaign(session, rep)
    (sequence,) = _sequences(session, campaign)
    assert _request(_client(session, app, rep), sequence).is_success
    assert _approve(_client(session, app, _admin(session)), sequence).is_success
    return campaign, sequence


def test_only_the_owning_rep_can_request(db_session: Session, app: FastAPI) -> None:
    """Another rep gets 404, an admin and a manager get 403; the lead stays Ready."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)

    assert _request(_client(db_session, app, make_user(db_session)), sequence).status_code == 404
    assert _request(_client(db_session, app, _admin(db_session)), sequence).status_code == 403
    manager = make_user(db_session, role=UserRole.MANAGER)
    assert _request(_client(db_session, app, manager), sequence).status_code == 403
    assert _sequences(db_session, campaign)[0].status is SequenceStatus.READY


def test_request_needs_a_ready_lead_in_a_review_campaign(db_session: Session, app: FastAPI) -> None:
    """A lead needing attention, an approved one, or a campaign still generating answers 409."""
    rep = make_user(db_session)
    client = _client(db_session, app, rep)
    campaign = _review_campaign(db_session, rep, sequences=0)
    attention = make_reviewable_sequence(
        db_session, campaign=campaign, status=SequenceStatus.NEEDS_ATTENTION
    )
    approved = make_reviewable_sequence(
        db_session, campaign=campaign, status=SequenceStatus.APPROVED
    )
    generating = make_reviewable_sequence(
        db_session, campaign=make_campaign(db_session, owner=rep, status=CampaignStatus.GENERATING)
    )

    for sequence in (attention, approved, generating):
        assert _request(client, sequence).status_code == 409


def test_request_changes_only_that_lead_and_both_logins_read_it(
    db_session: Session, app: FastAPI
) -> None:
    """One lead waits, the other does not; the campaign waits; each active admin gets one alert."""
    rep, admin = make_user(db_session), _admin(db_session)
    inactive_admin = make_user(db_session, role=UserRole.ADMIN, is_active=False)
    campaign = _review_campaign(db_session, rep, sequences=2)
    first, second = _sequences(db_session, campaign)
    rep_client, admin_client = _client(db_session, app, rep), _client(db_session, app, admin)
    assert _lead_states(rep_client, campaign, db_session) == ["not_requested", "not_requested"]

    answer = _request(rep_client, first)
    again = _request(rep_client, first)  # asking twice changes nothing

    assert answer.status_code == again.status_code == 200
    assert answer.json()["summary"]["approval_state"] == "requested"
    for client in (rep_client, admin_client):  # both logins read the same status
        assert _lead_states(client, campaign, db_session) == ["requested", "not_requested"]
        assert _campaign(client, campaign)["status"] == "waiting_for_approval"
    listed = admin_client.get(CAMPAIGNS_URL).json()["items"]
    assert [i["status"] for i in listed if i["id"] == str(campaign.id)] == ["waiting_for_approval"]
    stored = _sequences(db_session, campaign)
    assert (stored[0].status, stored[1].status) == (
        SequenceStatus.WAITING_FOR_APPROVAL,
        SequenceStatus.READY,
    )
    alerts = list(
        db_session.scalars(
            select(Notification).where(Notification.type == NotificationType.APPROVAL_REQUESTED)
        )
    )
    assert [alert.user_id for alert in alerts] == [admin.id]  # one, not for the inactive admin
    assert inactive_admin.id not in {alert.user_id for alert in alerts}
    assert len(_audit(db_session, "sequence.approval_requested")) == 1


def test_a_waiting_lead_cannot_be_changed_by_the_rep(db_session: Session, app: FastAPI) -> None:
    """While the admin decides, the rep's edit, regenerate and reject answer 409."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)
    rep_client = _client(db_session, app, rep)
    _request(rep_client, sequence)

    edit = rep_client.patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/1", json={"ai_sections": {"opening": "Rep"}}
    )
    regenerate = rep_client.post(f"{SEQUENCES_URL}/{sequence.id}/regenerate")
    reject = rep_client.post(f"{SEQUENCES_URL}/{sequence.id}/reject")

    assert (edit.status_code, regenerate.status_code, reject.status_code) == (409, 409, 409)
    assert _lead_states(rep_client, campaign, db_session) == ["requested"]


def test_approving_one_lead_leaves_the_others_and_the_campaign_follows(
    db_session: Session, app: FastAPI
) -> None:
    """Approve one of two waiting leads: it is approved, the campaign keeps waiting for the other,
    then goes back to Approved when none is left waiting."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep, sequences=2)
    first, second = _sequences(db_session, campaign)
    rep_client = _client(db_session, app, rep)
    admin_client = _client(db_session, app, _admin(db_session))
    _request(rep_client, first)
    _request(rep_client, second)

    assert _approve(admin_client, first).status_code == 200
    assert _lead_states(rep_client, campaign, db_session) == ["approved", "requested"]
    assert _campaign(rep_client, campaign)["status"] == "waiting_for_approval"
    assert _campaign(rep_client, campaign)["approved_count"] == 1

    assert _approve(admin_client, second).status_code == 200
    assert _lead_states(rep_client, campaign, db_session) == ["approved", "approved"]
    assert _campaign(admin_client, campaign)["status"] == "approved"


def test_approval_audit_lists_attachment_names_and_hashes(
    db_session: Session, app: FastAPI
) -> None:
    """The approve audit event carries each attachment's name and hash, and self_approved False."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)
    db_session.add(
        CampaignAttachment(
            campaign_id=campaign.id,
            filename="overview.pdf",
            content_type="application/pdf",
            size_bytes=10,
            sha256="a" * 64,
            storage_key="k" * 40,
        )
    )
    db_session.flush()
    _request(_client(db_session, app, rep), sequence)

    _approve(_client(db_session, app, _admin(db_session)), sequence)

    (event,) = _audit(db_session, "sequence.approved")
    assert event.summary["attachments"] == [{"filename": "overview.pdf", "sha256": "a" * 64}]
    assert event.summary["self_approved"] is False


def test_admin_cannot_approve_a_rep_lead_without_a_request(
    db_session: Session, app: FastAPI
) -> None:
    """No open request on a rep's lead: 409 and the lead stays Ready."""
    campaign = _review_campaign(db_session, make_user(db_session))
    (sequence,) = _sequences(db_session, campaign)

    answer = _approve(_client(db_session, app, _admin(db_session)), sequence)

    assert answer.status_code == 409
    assert _sequences(db_session, campaign)[0].status is SequenceStatus.READY


def test_admin_approves_their_own_lead_directly_and_it_is_audited(
    db_session: Session, app: FastAPI
) -> None:
    """An admin-owned campaign needs no request; the audit event says self_approved."""
    admin = _admin(db_session)
    campaign = _review_campaign(db_session, admin)
    (sequence,) = _sequences(db_session, campaign)

    answer = _approve(_client(db_session, app, admin), sequence)

    assert answer.status_code == 200
    (event,) = _audit(db_session, "sequence.approved")
    assert event.summary["self_approved"] is True


def test_reps_and_managers_cannot_approve_or_reject(db_session: Session, app: FastAPI) -> None:
    """The owning rep and a manager get 403 on approve and send-back; the request stays open."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)
    _request(_client(db_session, app, rep), sequence)
    manager = make_user(db_session, role=UserRole.MANAGER)

    for user in (rep, manager):
        client = _client(db_session, app, user)
        assert _approve(client, sequence).status_code == 403
        assert _send_back(client, sequence).status_code == 403
    assert _lead_states(_client(db_session, app, rep), campaign, db_session) == ["requested"]


def test_a_failed_final_check_blocks_the_approval(
    db_session: Session, app: FastAPI, engine: FakeDraftingEngine
) -> None:
    """A lead who became ineligible fails the re-check: 409, needs attention, request closed."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)
    lead = db_session.get(CampaignLead, sequence.campaign_lead_id)
    engine.ineligible_person_ids.add(lead.person_id)
    rep_client = _client(db_session, app, rep)
    _request(rep_client, sequence)

    answer = _approve(_client(db_session, app, _admin(db_session)), sequence)

    assert answer.status_code == 409
    (stored,) = _sequences(db_session, campaign)
    assert stored.status is SequenceStatus.NEEDS_ATTENTION
    assert "failed the final check" in stored.approval_feedback
    assert _campaign(rep_client, campaign)["status"] == "awaiting_review"


def test_send_back_returns_one_lead_with_feedback_and_the_rep_can_request_again(
    db_session: Session, app: FastAPI
) -> None:
    """Reject with feedback: only that lead goes back, the rep edits and requests again."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep, sequences=2)
    first, second = _sequences(db_session, campaign)
    rep_client = _client(db_session, app, rep)
    admin_client = _client(db_session, app, _admin(db_session))
    assert _send_back(admin_client, first).status_code == 409  # no request yet

    _request(rep_client, first)
    _request(rep_client, second)
    assert _send_back(admin_client, first, "  ").status_code == 422
    sent_back = _send_back(admin_client, first, "Shorten the opening")

    assert sent_back.status_code == 200
    assert _lead_states(rep_client, campaign, db_session) == ["changes_requested", "requested"]
    summary = sent_back.json()["summary"]
    assert summary["approval_feedback"] == "Shorten the opening"
    assert _campaign(rep_client, campaign)["status"] == "waiting_for_approval"  # second waits
    edit = rep_client.patch(
        f"{SEQUENCES_URL}/{first.id}/emails/1", json={"ai_sections": {"opening": "Shorter"}}
    )
    assert edit.status_code == 200
    again = _request(rep_client, first)
    assert again.status_code == 200
    assert again.json()["summary"]["approval_feedback"] is None
    assert _lead_states(rep_client, campaign, db_session) == ["requested", "requested"]
    assert len(_audit(db_session, "sequence.changes_requested")) == 1


def test_rejecting_the_only_waiting_lead_returns_the_campaign_to_review(
    db_session: Session, app: FastAPI
) -> None:
    """With no lead waiting and none approved, the campaign is back to review (not approved)."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)
    _request(_client(db_session, app, rep), sequence)

    _send_back(_client(db_session, app, _admin(db_session)), sequence)

    assert _campaign(_client(db_session, app, rep), campaign)["status"] == "awaiting_review"


def test_an_admin_edit_keeps_the_request_open(db_session: Session, app: FastAPI) -> None:
    """The reviewing admin's own edit leaves the lead waiting for approval."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)
    _request(_client(db_session, app, rep), sequence)

    edit = _client(db_session, app, _admin(db_session)).patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/1", json={"ai_sections": {"opening": "Admin"}}
    )

    assert edit.status_code == 200
    assert _lead_states(_client(db_session, app, rep), campaign, db_session) == ["requested"]


def test_editing_an_approved_lead_clears_only_its_approval(
    db_session: Session, app: FastAPI
) -> None:
    """Edit after approval: that lead is Ready again, the other approved lead keeps its approval."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep, sequences=2)
    first, second = _sequences(db_session, campaign)
    rep_client = _client(db_session, app, rep)
    admin_client = _client(db_session, app, _admin(db_session))
    for sequence in (first, second):
        _request(rep_client, sequence)
        _approve(admin_client, sequence)
    assert _campaign(rep_client, campaign)["status"] == "approved"

    edit = rep_client.patch(
        f"{SEQUENCES_URL}/{first.id}/emails/1", json={"ai_sections": {"opening": "Changed"}}
    )

    assert edit.status_code == 200
    assert _lead_states(rep_client, campaign, db_session) == ["not_requested", "approved"]
    assert _campaign(rep_client, campaign)["status"] == "approved"  # the other lead still is
    assert len(_audit(db_session, "sequence.approval_cleared")) == 1


def test_editing_the_only_approved_lead_reopens_the_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """With no approved lead left, the campaign goes back to review and cannot start."""
    rep = make_user(db_session)
    campaign, sequence = _approved_lead(db_session, app, rep)
    rep_client = _client(db_session, app, rep)

    rep_client.patch(
        f"{SEQUENCES_URL}/{sequence.id}/emails/1", json={"ai_sections": {"opening": "Changed"}}
    )

    assert _campaign(rep_client, campaign)["status"] == "awaiting_review"
    assert rep_client.post(f"{CAMPAIGNS_URL}/{campaign.id}/start").status_code == 409


def test_regenerating_an_approved_lead_clears_its_approval(
    db_session: Session, app: FastAPI
) -> None:
    """Regenerate after approval revokes that lead's approval."""
    rep = make_user(db_session)
    campaign, sequence = _approved_lead(db_session, app, rep)

    answer = _client(db_session, app, rep).post(f"{SEQUENCES_URL}/{sequence.id}/regenerate")

    assert answer.status_code == 200
    (stored,) = _sequences(db_session, campaign)
    assert stored.status is SequenceStatus.GENERATING
    assert stored.approval_requested_at is None


def test_a_changed_attachment_list_clears_every_approval(db_session: Session, app: FastAPI) -> None:
    """Files go with every first email, so every approved lead is Ready again; waiting ones too."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep, sequences=3)
    approved, waiting, other = _sequences(db_session, campaign)
    rep_client = _client(db_session, app, rep)
    admin_client = _client(db_session, app, _admin(db_session))
    _request(rep_client, approved)
    _approve(admin_client, approved)
    _request(rep_client, waiting)

    clear_campaign_approvals(db_session, db_session.get(Campaign, campaign.id), rep, None)
    db_session.commit()

    assert _lead_states(rep_client, campaign, db_session) == ["not_requested"] * 3
    assert _campaign(rep_client, campaign)["status"] == "awaiting_review"
    assert len(_audit(db_session, "campaign.drafts_signoff_cleared")) == 1
    assert other.id  # the untouched lead is unaffected (still Ready)


def test_the_old_campaign_level_approval_routes_are_gone(db_session: Session, app: FastAPI) -> None:
    """The campaign-wide approve-drafts, reject-drafts, undo-approval and bulk-approve routes no longer exist.

    The campaign-wide request-approval route is deliberately back (whole-campaign request), so it is
    not listed here.
    """
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep)
    (sequence,) = _sequences(db_session, campaign)
    client = _client(db_session, app, _admin(db_session))

    gone = [
        client.post(f"{CAMPAIGNS_URL}/{campaign.id}/approve-drafts"),
        client.post(f"{CAMPAIGNS_URL}/{campaign.id}/reject-drafts", json={"feedback": "x"}),
        client.post(f"{SEQUENCES_URL}/{sequence.id}/undo-approval"),
        client.post(f"{SEQUENCES_URL}/bulk-approve", json={"sequence_ids": [str(sequence.id)]}),
    ]

    assert all(answer.status_code in (404, 405) for answer in gone)


def test_a_rep_cannot_start_or_resume_without_an_approved_lead(
    db_session: Session, app: FastAPI
) -> None:
    """Start and resume answer 409 `drafts_not_approved` while no lead is approved."""
    rep = make_user(db_session)
    client = _client(db_session, app, rep)
    approved_status = make_campaign(db_session, owner=rep, status=CampaignStatus.APPROVED)
    paused = make_campaign(db_session, owner=rep, status=CampaignStatus.PAUSED)

    start = client.post(f"{CAMPAIGNS_URL}/{approved_status.id}/start")
    resume = client.post(f"{CAMPAIGNS_URL}/{paused.id}/resume")

    assert (start.status_code, start.json()["code"]) == (409, "drafts_not_approved")
    assert (resume.status_code, resume.json()["code"]) == (409, "drafts_not_approved")


def test_a_campaign_with_a_waiting_lead_cannot_start(db_session: Session, app: FastAPI) -> None:
    """Start needs the campaign Approved: while any lead waits it answers 409 campaign_state."""
    rep = make_user(db_session)
    campaign = _review_campaign(db_session, rep, sequences=2)
    first, second = _sequences(db_session, campaign)
    rep_client = _client(db_session, app, rep)
    admin_client = _client(db_session, app, _admin(db_session))
    _request(rep_client, first)
    _approve(admin_client, first)
    _request(rep_client, second)

    answer = rep_client.post(f"{CAMPAIGNS_URL}/{campaign.id}/start")

    assert (answer.status_code, answer.json()["code"]) == (409, "campaign_state")
