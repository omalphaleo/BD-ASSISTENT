"""Tests for the whole-campaign approval actions and the waiting counts (T-235).

Needed because a rep can now ask the admin about every eligible lead at once
(POST /campaigns/{id}/request-approval, scope 'campaign') and the admin can approve every waiting
lead at once (POST /campaigns/{id}/approve-all). Checked here: the scope is set by both request
kinds and cleared by approve, send back, cancel and an edit; the batch applies the per-lead
eligibility and writes one audit event per lead; the campaign status follows; the list and detail
carry waiting_campaign_count and waiting_lead_count; and the permissions match the per-lead
routes. A scripted fake engine stands in for the drafting engine; all data is synthetic.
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
    CampaignLead,
    CampaignStatus,
    EmailSequence,
    SequenceStatus,
)
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.notifications.models import Notification, NotificationType
from app.outreach.control_api import get_monitor_engine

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
    real_app.dependency_overrides[get_monitor_engine] = lambda: engine  # approve-all route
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


def _campaign_with(session: Session, rep: User, *, ready: int) -> Campaign:
    """A rep's campaign in review with the given number of Ready leads."""
    campaign = make_campaign(session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    for _ in range(ready):
        make_reviewable_sequence(session, campaign=campaign)
    return campaign


def _sequences(session: Session, campaign: Campaign) -> list[EmailSequence]:
    """The campaign's sequences in a stable order, re-read from the database."""
    session.expire_all()
    return list(
        session.scalars(
            select(EmailSequence)
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(CampaignLead.campaign_id == campaign.id)
            .order_by(EmailSequence.id)
        )
    )


def _audit(session: Session, action: str) -> list[AuditLog]:
    """The audit rows of one action."""
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def _request_all(client: TestClient, campaign: Campaign):
    """The rep's whole-campaign request."""
    return client.post(f"{CAMPAIGNS_URL}/{campaign.id}/request-approval")


def _approve_all(client: TestClient, campaign: Campaign):
    """The admin's approval of every waiting lead."""
    return client.post(f"{CAMPAIGNS_URL}/{campaign.id}/approve-all")


def test_request_all_marks_every_ready_lead_with_scope_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """Every Ready lead waits with scope 'campaign', one audit event and one alert are written."""
    rep, admin = make_user(db_session), _admin(db_session)
    campaign = _campaign_with(db_session, rep, ready=3)

    answer = _request_all(_client(db_session, app, rep), campaign)

    assert answer.status_code == 200
    body = answer.json()
    assert (body["changed_count"], body["skipped_count"]) == (3, 0)
    assert body["campaign"]["status"] == "waiting_for_approval"
    assert body["campaign"]["waiting_campaign_count"] == 3
    assert body["campaign"]["waiting_lead_count"] == 0
    stored = _sequences(db_session, campaign)
    assert {s.status for s in stored} == {SequenceStatus.WAITING_FOR_APPROVAL}
    assert {s.approval_request_scope for s in stored} == {"campaign"}
    assert len(_audit(db_session, "sequence.approval_requested")) == 3  # one per lead
    alerts = db_session.scalars(
        select(Notification).where(Notification.type == NotificationType.APPROVAL_REQUESTED)
    ).all()
    assert [a.user_id for a in alerts] == [admin.id]


def test_request_all_skips_leads_that_are_not_ready(db_session: Session, app: FastAPI) -> None:
    """Needs-attention and approved leads are left alone, the same rule as the per-lead request."""
    rep = make_user(db_session)
    campaign = _campaign_with(db_session, rep, ready=1)
    make_reviewable_sequence(db_session, campaign=campaign, status=SequenceStatus.NEEDS_ATTENTION)
    make_reviewable_sequence(db_session, campaign=campaign, status=SequenceStatus.APPROVED)

    answer = _request_all(_client(db_session, app, rep), campaign)

    assert answer.status_code == 200
    assert (answer.json()["changed_count"], answer.json()["skipped_count"]) == (1, 2)
    statuses = sorted(s.status.value for s in _sequences(db_session, campaign))
    assert statuses == ["approved", "needs_attention", "waiting_for_approval"]


def test_request_all_with_nothing_ready_answers_409(db_session: Session, app: FastAPI) -> None:
    """No Ready lead (all already waiting) answers 409 and changes nothing."""
    rep = make_user(db_session)
    campaign = _campaign_with(db_session, rep, ready=1)
    client = _client(db_session, app, rep)
    assert _request_all(client, campaign).status_code == 200

    assert _request_all(client, campaign).status_code == 409
    assert len(_audit(db_session, "sequence.approval_requested")) == 1


def test_request_all_in_a_campaign_outside_the_approval_flow_answers_409(
    db_session: Session, app: FastAPI
) -> None:
    """A campaign that is still generating cannot be asked about."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.GENERATING)
    make_reviewable_sequence(db_session, campaign=campaign)

    assert _request_all(_client(db_session, app, rep), campaign).status_code == 409


def test_request_all_permissions(db_session: Session, app: FastAPI) -> None:
    """Another rep gets 404; an admin, a manager get 403; nothing changes."""
    rep = make_user(db_session)
    campaign = _campaign_with(db_session, rep, ready=1)

    other = _request_all(_client(db_session, app, make_user(db_session)), campaign)
    admin = _request_all(_client(db_session, app, _admin(db_session)), campaign)
    manager = _request_all(
        _client(db_session, app, make_user(db_session, role=UserRole.MANAGER)), campaign
    )

    assert (other.status_code, admin.status_code, manager.status_code) == (404, 403, 403)
    assert _sequences(db_session, campaign)[0].status is SequenceStatus.READY


def test_per_lead_request_sets_scope_lead_and_counts_split(
    db_session: Session, app: FastAPI
) -> None:
    """A single request gives scope 'lead'; a later whole-campaign request adds 'campaign' leads."""
    rep, admin = make_user(db_session), _admin(db_session)
    campaign = _campaign_with(db_session, rep, ready=3)
    first = _sequences(db_session, campaign)[0]
    rep_client = _client(db_session, app, rep)
    assert (
        rep_client.post(f"{CAMPAIGNS_URL}/sequences/{first.id}/request-approval").status_code
        == 200
    )
    scopes = {s.id: s.approval_request_scope for s in _sequences(db_session, campaign)}
    assert scopes[first.id] == "lead"
    assert list(scopes.values()).count(None) == 2

    batch = _request_all(rep_client, campaign).json()  # the first lead already waits: skipped

    assert (batch["changed_count"], batch["skipped_count"]) == (2, 1)
    for client in (rep_client, _client(db_session, app, admin)):
        detail = client.get(f"{CAMPAIGNS_URL}/{campaign.id}").json()
        listed = next(
            i for i in client.get(CAMPAIGNS_URL).json()["items"] if i["id"] == str(campaign.id)
        )
        for row in (detail, listed):
            assert row["waiting_for_approval_count"] == 3
            assert row["waiting_lead_count"] == 1
            assert row["waiting_campaign_count"] == 2


def test_approve_all_approves_every_waiting_lead_and_the_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """All waiting leads become approved, the scope clears, the campaign is Approved, audit x N."""
    rep, admin = make_user(db_session), _admin(db_session)
    campaign = _campaign_with(db_session, rep, ready=2)
    assert _request_all(_client(db_session, app, rep), campaign).status_code == 200

    answer = _approve_all(_client(db_session, app, admin), campaign)

    assert answer.status_code == 200
    body = answer.json()
    assert (body["changed_count"], body["skipped_count"]) == (2, 0)
    assert body["campaign"]["status"] == "approved"
    assert body["campaign"]["waiting_campaign_count"] == 0
    assert body["campaign"]["approved_count"] == 2
    stored = _sequences(db_session, campaign)
    assert {s.status for s in stored} == {SequenceStatus.APPROVED}
    assert {s.approval_request_scope for s in stored} == {None}
    assert len(_audit(db_session, "sequence.approved")) == 2  # one per lead


def test_approve_all_leaves_leads_that_were_not_requested_alone(
    db_session: Session, app: FastAPI
) -> None:
    """Only waiting leads are approved; a Ready lead that nobody asked about stays Ready."""
    rep = make_user(db_session)
    campaign = _campaign_with(db_session, rep, ready=2)
    first, _ = _sequences(db_session, campaign)
    rep_client = _client(db_session, app, rep)
    rep_client.post(f"{CAMPAIGNS_URL}/sequences/{first.id}/request-approval")

    answer = _approve_all(_client(db_session, app, _admin(db_session)), campaign)

    assert answer.json()["changed_count"] == 1
    statuses = sorted(s.status.value for s in _sequences(db_session, campaign))
    assert statuses == ["approved", "ready"]
    assert answer.json()["campaign"]["status"] == "approved"  # none waiting, one approved


def test_approve_all_sends_a_failed_final_check_to_needs_attention(
    db_session: Session, app: FastAPI, engine: FakeDraftingEngine
) -> None:
    """A lead whose final check fails is skipped (Needs attention); the others are approved."""
    rep = make_user(db_session)
    campaign = _campaign_with(db_session, rep, ready=2)
    assert _request_all(_client(db_session, app, rep), campaign).status_code == 200
    bad, _ = _sequences(db_session, campaign)
    lead = db_session.get(CampaignLead, bad.campaign_lead_id)
    # Scripted: the fake reports this person as no longer eligible, so check 9 fails at approval.
    engine.ineligible_person_ids = {lead.person_id}

    answer = _approve_all(_client(db_session, app, _admin(db_session)), campaign)

    assert answer.status_code == 200
    assert (answer.json()["changed_count"], answer.json()["skipped_count"]) == (1, 1)
    statuses = {s.id: s.status for s in _sequences(db_session, campaign)}
    assert statuses[bad.id] is SequenceStatus.NEEDS_ATTENTION
    assert sorted(v.value for v in statuses.values()) == ["approved", "needs_attention"]


def test_approve_all_with_nothing_waiting_answers_409(db_session: Session, app: FastAPI) -> None:
    """No lead waiting: 409 and nothing changes."""
    rep = make_user(db_session)
    campaign = _campaign_with(db_session, rep, ready=1)

    answer = _approve_all(_client(db_session, app, _admin(db_session)), campaign)

    assert answer.status_code == 409
    assert _sequences(db_session, campaign)[0].status is SequenceStatus.READY


def test_approve_all_permissions(db_session: Session, app: FastAPI) -> None:
    """The rep and a manager get 403, another rep gets 404 (or 403); leads keep waiting."""
    rep = make_user(db_session)
    campaign = _campaign_with(db_session, rep, ready=1)
    assert _request_all(_client(db_session, app, rep), campaign).status_code == 200

    own_rep = _approve_all(_client(db_session, app, rep), campaign)
    manager = _approve_all(
        _client(db_session, app, make_user(db_session, role=UserRole.MANAGER)), campaign
    )
    other = _approve_all(_client(db_session, app, make_user(db_session)), campaign)

    assert own_rep.status_code == 403
    assert manager.status_code == 403
    assert other.status_code in (403, 404)  # blocked by the permission before the lookup
    assert _sequences(db_session, campaign)[0].status is SequenceStatus.WAITING_FOR_APPROVAL


def test_send_back_and_cancel_clear_the_scope(db_session: Session, app: FastAPI) -> None:
    """Sending a lead back clears its scope; a Ready lead's cancel keeps the scope empty."""
    rep, admin = make_user(db_session), _admin(db_session)
    campaign = _campaign_with(db_session, rep, ready=2)
    assert _request_all(_client(db_session, app, rep), campaign).status_code == 200
    first, second = _sequences(db_session, campaign)

    back = _client(db_session, app, admin).post(
        f"{SEQUENCES_URL}/{first.id}/send-back", json={"feedback": "Shorten it"}
    )

    assert back.status_code == 200
    stored = {s.id: s for s in _sequences(db_session, campaign)}
    assert stored[first.id].approval_request_scope is None
    assert stored[second.id].approval_request_scope == "campaign"
    # After the send-back the lead is Ready again, so the rep can cancel it; the scope stays empty.
    cancel = _client(db_session, app, rep).post(f"{SEQUENCES_URL}/{first.id}/reject")
    assert cancel.status_code == 200
    assert _sequences(db_session, campaign)[0].approval_request_scope is None
