"""Tests for POST /campaigns/{id}/leads, adding leads to a campaign (T-459, T-202).

Runs on a real PostgreSQL.

Needed because the route must apply the same eligibility reasons as campaign creation, attach only
eligible people, accept a campaign in review, waiting for approval or approved (drafting only the
new lead and leaving every other lead's drafts and approvals alone), refuse the stages that do not
allow adding and a fully approved campaign without changing them, keep the owner-only rule of the
other campaign edits, and write one audit entry that holds ids, counts and the previous status
only. Users and leads are synthetic; sign-in uses a real session cookie; the draft queue is a
recording fake and the drafting engine a fake (no Gemini call).
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import (
    FakeDraftingEngine,
    RecordingSequenceQueue,
    make_campaign,
    make_campaign_lead,
    make_email_draft,
    make_email_sequence,
)
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.leads import (
    make_company,
    make_lead_status_flag,
    make_person,
    make_person_email,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.api import get_sequence_queue
from app.campaigns.drafting import run_draft
from app.campaigns.models import (
    ApprovalRequestScope,
    Campaign,
    CampaignLead,
    CampaignStatus,
    EligibilityResult,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import LeadStatusFlagType, Person
from app.main import app as real_app


@pytest.fixture
def queue() -> RecordingSequenceQueue:
    """The recording stand-in for the draft job queue; tests read which sequences it was given."""
    return RecordingSequenceQueue()


@pytest.fixture
def app(db_session: Session, queue: RecordingSequenceQueue) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session and the recording queue."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_sequence_queue] = lambda: queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _eligible(session: Session) -> Person:
    """A person (with a company, so the drafting facts are complete) with a verified work address."""
    company = make_company(session, industry="Software", employee_count=120)
    person = make_person(session, company_id=company.id, title="CTO")
    make_person_email(session, person=person, verification_status="verified")
    return person


def _url(campaign: Campaign) -> str:
    """The add-leads URL of a campaign."""
    return f"/campaigns/{campaign.id}/leads"


def _stored(session: Session, campaign: Campaign) -> set[uuid.UUID]:
    """The person ids stored on the campaign."""
    return set(
        session.scalars(
            select(CampaignLead.person_id).where(CampaignLead.campaign_id == campaign.id)
        )
    )


def test_adds_eligible_leads_to_a_draft_campaign(db_session: Session, app: FastAPI) -> None:
    """Two eligible people are attached as eligible rows and listed in `added`."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    first, second = _eligible(db_session), _eligible(db_session)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(first.id), str(second.id)]}
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["person_id"] for item in body["added"]] == [str(first.id), str(second.id)]
    assert body["skipped"] == []
    assert _stored(db_session, campaign) == {first.id, second.id}
    rows = db_session.scalars(select(CampaignLead).where(CampaignLead.campaign_id == campaign.id))
    assert all(row.exclusion_reason is None for row in rows)


def test_each_skip_reason_is_reported_without_failing_the_others(
    db_session: Session, app: FastAPI
) -> None:
    """Opted out, no email, flagged, cooling-off, already-in and unknown ids are skipped."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    good = _eligible(db_session)
    opted_out = make_person(db_session)
    address = make_person_email(db_session, person=opted_out).normalized_address
    make_opt_out(db_session, email_normalized=address)
    no_email = make_person(db_session)
    qualified = _eligible(db_session)
    make_lead_status_flag(db_session, person=qualified, flag_type=LeadStatusFlagType.QUALIFIED)
    cooling = make_person(db_session, last_contacted_at=now())
    make_person_email(db_session, person=cooling, verification_status="verified")
    member = _eligible(db_session)
    make_campaign_lead(db_session, campaign=campaign, person=member)
    unknown = uuid.uuid4()
    ids = [good, opted_out, no_email, qualified, cooling, member]

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [*(str(p.id) for p in ids), str(unknown)]}
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["person_id"] for item in body["added"]] == [str(good.id)]
    assert {item["person_id"]: item["reason"] for item in body["skipped"]} == {
        str(opted_out.id): "opted_out",
        str(no_email.id): "no_usable_email",
        str(qualified.id): "qualified_or_handed_off",
        str(cooling.id): "cooling_off",
        str(member.id): "already_in_campaign",
        str(unknown): "not_found",
    }
    assert _stored(db_session, campaign) == {good.id, member.id}


def test_only_unknown_ids_are_all_skipped_as_not_found(db_session: Session, app: FastAPI) -> None:
    """Ids that belong to nobody: 200, nothing added, every id skipped as not_found."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    unknown = uuid.uuid4()

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(unknown)]}
    )

    assert response.status_code == 200
    assert response.json() == {
        "added": [],
        "skipped": [{"person_id": str(unknown), "reason": "not_found"}],
    }


@pytest.mark.parametrize(
    "status",
    [
        CampaignStatus.GENERATING,
        CampaignStatus.RUNNING,
        CampaignStatus.PAUSED,
        CampaignStatus.PENDING_ADMIN_APPROVAL,
        CampaignStatus.COMPLETED,
        CampaignStatus.CANCELLED,
    ],
)
def test_a_campaign_that_is_not_a_draft_is_refused_and_unchanged(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue, status: CampaignStatus
) -> None:
    """Generating, running, paused, pending admin approval, completed, cancelled: 409, nothing stored."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=status)
    person = _eligible(db_session)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(person.id)]}
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Contacts cannot be added to the campaign in its current stage."
    }
    assert _stored(db_session, campaign) == set()
    assert queue.calls == []
    db_session.refresh(campaign)
    assert campaign.status is status


def _lead_with_sequence(
    session: Session, campaign: Campaign, status: SequenceStatus, **overrides: object
) -> EmailSequence:
    """An existing lead of the campaign with a sequence in the given status and one draft."""
    lead = make_campaign_lead(session, campaign=campaign, person=_eligible(session))
    sequence = make_email_sequence(session, campaign_lead=lead, status=status, **overrides)
    make_email_draft(session, sequence=sequence, subject="Hello", body="Original text")
    return sequence


def _snapshot(session: Session, sequence: EmailSequence) -> tuple[object, ...]:
    """Status, approval request fields and draft texts of a sequence, to prove nothing changed."""
    session.refresh(sequence)
    drafts = session.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id))
    return (
        sequence.status,
        sequence.approval_request_scope,
        sequence.approval_requested_at,
        sorted((draft.subject, draft.body) for draft in drafts),
    )


def _new_sequence(session: Session, campaign: Campaign, person: Person) -> EmailSequence:
    """The sequence the add created for the person."""
    return session.scalars(
        select(EmailSequence)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(CampaignLead.campaign_id == campaign.id, CampaignLead.person_id == person.id)
    ).one()


def test_adding_in_review_drafts_only_the_new_lead(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """In review: one generating sequence for the new lead, campaign generating, one job for it only."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    existing = _lead_with_sequence(db_session, campaign, SequenceStatus.READY)
    before = _snapshot(db_session, existing)
    person = _eligible(db_session)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(person.id)]}
    )

    assert response.status_code == 200
    assert [item["person_id"] for item in response.json()["added"]] == [str(person.id)]
    new = _new_sequence(db_session, campaign, person)
    assert new.status is SequenceStatus.GENERATING
    assert queue.calls == [[new.id]]  # one job, for the new sequence only
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.GENERATING
    assert _snapshot(db_session, existing) == before  # the other lead is untouched
    sequence_count = db_session.scalar(
        select(func.count())
        .select_from(EmailSequence)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(CampaignLead.campaign_id == campaign.id)
    )
    assert sequence_count == 2
    entry = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "campaign.leads_added")
    ).one()
    assert entry.summary["previous_status"] == "awaiting_review"


def test_adding_in_review_returns_to_review_after_the_new_draft(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """The queued job drafts the new lead and the campaign goes back to In review."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    _lead_with_sequence(db_session, campaign, SequenceStatus.READY)
    person = _eligible(db_session)
    _client(db_session, app, rep).post(_url(campaign), json={"person_ids": [str(person.id)]})

    run_draft(db_session, queue.queued[0], FakeDraftingEngine())

    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.AWAITING_REVIEW
    assert _new_sequence(db_session, campaign, person).status is SequenceStatus.READY


def test_adding_while_waiting_keeps_the_open_request_and_returns_to_waiting(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """Waiting for approval: the other lead's request survives and the campaign returns to waiting."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.WAITING_FOR_APPROVAL)
    waiting = _lead_with_sequence(
        db_session,
        campaign,
        SequenceStatus.WAITING_FOR_APPROVAL,
        approval_requested_at=now(),
        approval_request_scope=ApprovalRequestScope.LEAD.value,
    )
    before = _snapshot(db_session, waiting)
    person = _eligible(db_session)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(person.id)]}
    )

    assert response.status_code == 200
    assert _snapshot(db_session, waiting) == before  # request still open
    run_draft(db_session, queue.queued[0], FakeDraftingEngine())
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.WAITING_FOR_APPROVAL
    assert _snapshot(db_session, waiting) == before


def test_adding_when_approved_but_not_everyone_works_and_returns_to_approved(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """Approved with one lead still Ready: the add works, the approved lead stays approved after finalize."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.APPROVED)
    approved = _lead_with_sequence(db_session, campaign, SequenceStatus.APPROVED)
    _lead_with_sequence(db_session, campaign, SequenceStatus.READY)
    before = _snapshot(db_session, approved)
    person = _eligible(db_session)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(person.id)]}
    )

    assert response.status_code == 200
    run_draft(db_session, queue.queued[0], FakeDraftingEngine())
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.APPROVED
    assert _snapshot(db_session, approved) == before


def test_a_fully_approved_campaign_is_refused_and_unchanged(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """Every active lead approved: 409 with the new message, no row, no job, status unchanged."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.APPROVED)
    _lead_with_sequence(db_session, campaign, SequenceStatus.APPROVED)
    excluded = make_campaign_lead(
        db_session,
        campaign=campaign,
        person=_eligible(db_session),
        eligibility_result=EligibilityResult.EXCLUDED,
        exclusion_reason="opted_out",
    )  # an excluded lead has no sequence and never blocks "fully approved"
    person = _eligible(db_session)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(person.id)]}
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "All leads are already approved, so contacts can no longer be added."
    }
    assert person.id not in _stored(db_session, campaign)
    assert excluded.person_id in _stored(db_session, campaign)
    assert queue.calls == []
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.APPROVED


def test_nothing_is_drafted_when_every_person_is_skipped_in_review(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """In review, only a skipped person: reported, not stored, no job and the status stays."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    _lead_with_sequence(db_session, campaign, SequenceStatus.READY)
    no_email = make_person(db_session)
    before = _stored(db_session, campaign)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(no_email.id)]}
    )

    assert response.status_code == 200
    assert response.json()["skipped"] == [
        {"person_id": str(no_email.id), "reason": "no_usable_email"}
    ]
    assert _stored(db_session, campaign) == before
    assert queue.calls == []
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.AWAITING_REVIEW


def test_adding_to_a_draft_creates_no_sequence_and_no_job(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """A draft campaign is unchanged by T-202: no sequence at add time, no job, still a draft."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    person = _eligible(db_session)

    _client(db_session, app, rep).post(_url(campaign), json={"person_ids": [str(person.id)]})

    assert db_session.scalar(select(func.count()).select_from(EmailSequence)) == 0
    assert queue.calls == []
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.DRAFT


@pytest.mark.parametrize("status", [CampaignStatus.DRAFT, CampaignStatus.AWAITING_REVIEW])
def test_only_the_owner_may_add(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue, status: CampaignStatus
) -> None:
    """Another rep gets 404, a manager and an admin 403 (read-only), and nothing is stored or queued."""
    owner = make_user(db_session)
    campaign = make_campaign(db_session, owner=owner, status=status)
    person = _eligible(db_session)
    body = {"person_ids": [str(person.id)]}

    other_rep = _client(db_session, app, make_user(db_session)).post(_url(campaign), json=body)
    manager = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER)).post(
        _url(campaign), json=body
    )
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN)).post(
        _url(campaign), json=body
    )

    assert other_rep.status_code == 404
    assert manager.status_code == 403
    assert admin.status_code == 403
    assert _stored(db_session, campaign) == set()
    assert queue.calls == []


def test_bad_bodies_are_refused(db_session: Session, app: FastAPI) -> None:
    """An empty list, a repeated id and more than 500 ids are all 422."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    client = _client(db_session, app, rep)
    one = str(uuid.uuid4())

    assert client.post(_url(campaign), json={"person_ids": []}).status_code == 422
    assert client.post(_url(campaign), json={"person_ids": [one, one]}).status_code == 422
    too_many = [str(uuid.uuid4()) for _ in range(501)]
    assert client.post(_url(campaign), json={"person_ids": too_many}).status_code == 422


def test_one_audit_entry_holds_ids_and_counts_only(db_session: Session, app: FastAPI) -> None:
    """One `campaign.leads_added` row: campaign id as object, added ids, skipped count, previous status."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    good = _eligible(db_session)
    unknown = uuid.uuid4()

    _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(good.id), str(unknown)]}
    )

    entries = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "campaign.leads_added")
    ).all()
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.object_type, entry.object_id) == ("campaign", str(campaign.id))
    assert entry.actor_user_id == rep.id
    assert entry.summary == {
        "added_person_ids": [str(good.id)],
        "skipped_count": 1,
        "previous_status": "draft",
    }


def test_create_campaign_still_keeps_excluded_leads(db_session: Session, app: FastAPI) -> None:
    """Creation is unchanged: an opted-out person is stored as an excluded lead with the reason."""
    rep = make_user(db_session)
    person = make_person(db_session)
    address = make_person_email(db_session, person=person).normalized_address
    make_opt_out(db_session, email_normalized=address)

    response = _client(db_session, app, rep).post(
        "/campaigns", json={"name": "Keep excluded", "person_ids": [str(person.id)]}
    )

    assert response.status_code == 201
    row = db_session.scalars(
        select(CampaignLead).where(CampaignLead.campaign_id == uuid.UUID(response.json()["id"]))
    ).one()
    assert (row.person_id, row.exclusion_reason) == (person.id, "opted_out")
