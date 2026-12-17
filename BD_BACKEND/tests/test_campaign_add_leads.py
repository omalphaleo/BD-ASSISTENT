"""Tests for POST /campaigns/{id}/leads, adding leads to a draft campaign (T-459).

Runs on a real PostgreSQL.

Needed because the route must apply the same eligibility reasons as campaign creation, attach only
eligible people, refuse any campaign that is no longer a draft without changing it, keep the
owner-only rule of the other campaign edits, and write one audit entry that holds ids and counts
only. Users and leads are synthetic; sign-in uses a real session cookie.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import RecordingSequenceQueue, make_campaign, make_campaign_lead
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.leads import make_lead_status_flag, make_person, make_person_email
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.api import get_sequence_queue
from app.campaigns.models import Campaign, CampaignLead, CampaignStatus
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import LeadStatusFlagType, Person
from app.main import app as real_app


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_sequence_queue] = RecordingSequenceQueue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _eligible(session: Session) -> Person:
    """A person with a verified work address and no blocking reason."""
    person = make_person(session)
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
    [CampaignStatus.GENERATING, CampaignStatus.AWAITING_REVIEW, CampaignStatus.RUNNING],
)
def test_a_campaign_that_is_not_a_draft_is_refused_and_unchanged(
    db_session: Session, app: FastAPI, status: CampaignStatus
) -> None:
    """Any state after submit: 409 with the fixed message and no lead is stored."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=status)
    person = _eligible(db_session)

    response = _client(db_session, app, rep).post(
        _url(campaign), json={"person_ids": [str(person.id)]}
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "Leads can only be added while the campaign is a draft."}
    assert _stored(db_session, campaign) == set()


def test_only_the_owner_may_add(db_session: Session, app: FastAPI) -> None:
    """Another rep gets 404, an admin 403 (read-only, as for submit), and nothing is stored."""
    owner = make_user(db_session)
    campaign = make_campaign(db_session, owner=owner)
    person = _eligible(db_session)
    body = {"person_ids": [str(person.id)]}

    other_rep = _client(db_session, app, make_user(db_session)).post(_url(campaign), json=body)
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN)).post(
        _url(campaign), json=body
    )

    assert other_rep.status_code == 404
    assert admin.status_code == 403
    assert _stored(db_session, campaign) == set()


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
    """One `campaign.leads_added` row: campaign id as object, added ids and the skipped count."""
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
    assert entry.summary == {"added_person_ids": [str(good.id)], "skipped_count": 1}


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
