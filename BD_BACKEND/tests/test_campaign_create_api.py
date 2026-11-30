"""Tests for the /campaigns create, submit, list and detail endpoints on a real PostgreSQL (M4-B1).

Needed because campaign creation must reuse the M3 eligibility service exactly (opted-out leads
always excluded, exclusion counts equal the service), keep excluded leads with their reason,
enforce ownership (a rep sees only own campaigns, managers and admins are read-only) and write an
audit event without lead data. Users and leads are synthetic; sign-in uses a real session cookie.
"""

import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import RecordingSequenceQueue, make_campaign, make_campaign_lead
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.leads import make_company, make_lead_status_flag, make_person, make_person_email
from factories.search import make_owned_segment
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns import selection
from app.campaigns.api import get_sequence_queue
from app.campaigns.models import Campaign, CampaignLead, CampaignStatus, EligibilityResult
from app.compliance.eligibility import build_context, ineligible_expression
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import LeadStatusFlagType, Person
from app.main import app as real_app

CAMPAIGNS_URL = "/campaigns"
SECRET_TERM = "confidential-campaign-term"
INDUSTRY = "Campaign Test Industry"
# Excluded reasons of the pool below, in EligibilityReason order.
POOL_EXCLUSIONS = {"opted_out": 1, "no_usable_email": 1, "qualified_or_handed_off": 1}


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    # Submit queues draft jobs; record them instead of reaching the job queue.
    real_app.dependency_overrides[get_sequence_queue] = RecordingSequenceQueue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _lead(
    session: Session, company_id: uuid.UUID, *, with_email: bool = True
) -> tuple[Person, str]:
    """A person of the test company and their email address ("" if none); eligible by default."""
    person = make_person(session, company_id=company_id)
    address = make_person_email(session, person=person).normalized_address if with_email else ""
    return person, address


@pytest.fixture
def pool(db_session: Session) -> dict[str, Person]:
    """Four leads of one industry: eligible, opted out, qualified (flag) and without an email."""
    company = make_company(db_session, industry=INDUSTRY)
    eligible, _ = _lead(db_session, company.id)
    opted_out, address = _lead(db_session, company.id)
    make_opt_out(db_session, email_normalized=address)
    qualified, _ = _lead(db_session, company.id)
    make_lead_status_flag(db_session, person=qualified, flag_type=LeadStatusFlagType.QUALIFIED)
    no_email, _ = _lead(db_session, company.id, with_email=False)
    return {
        "eligible": eligible,
        "opted_out": opted_out,
        "qualified": qualified,
        "no_email": no_email,
    }


def _filters() -> dict[str, object]:
    """The filter that matches exactly the pool's company."""
    return {"industries": [INDUSTRY]}


def _create(client: TestClient, **fields: Any) -> Response:
    """POST a campaign with the pool filter unless the test overrides it."""
    return client.post(CAMPAIGNS_URL, json={"name": "Q1 push", "filters": _filters(), **fields})


def test_anonymous_user_gets_401(db_session: Session, app: FastAPI) -> None:
    """Without a session the list answers 401; a write is stopped first by CSRF (403)."""
    client = _client(db_session, app, None)

    assert client.get(CAMPAIGNS_URL).status_code == 401
    assert client.post(CAMPAIGNS_URL, json={"name": "x", "filters": {}}).status_code == 403


def test_create_stores_every_lead_with_its_eligibility(
    db_session: Session, app: FastAPI, pool: dict[str, Person]
) -> None:
    """Create from filters: draft campaign, all four leads kept, excluded ones with a reason."""
    rep = make_user(db_session)
    response = _create(_client(db_session, app, rep))

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "draft"
    assert body["owner"]["id"] == str(rep.id)
    assert body["mailbox_id"] is None
    assert body["sequence_config"] == {
        "follow_up_1_business_day": 3,
        "follow_up_2_business_day": 7,
    }
    assert (body["lead_count"], body["eligible_count"], body["excluded_count"]) == (4, 1, 3)
    assert body["exclusions"] == [{"reason": r, "count": n} for r, n in POOL_EXCLUSIONS.items()]
    stored = {
        row.person_id: row.exclusion_reason
        for row in db_session.scalars(
            select(CampaignLead).where(CampaignLead.campaign_id == uuid.UUID(body["id"]))
        )
    }
    assert stored[pool["eligible"].id] is None
    assert stored[pool["opted_out"].id] == "opted_out"
    assert stored[pool["no_email"].id] == "no_usable_email"
    assert stored[pool["qualified"].id] == "qualified_or_handed_off"


def test_opted_out_lead_is_excluded_even_when_the_filter_hides_it(
    db_session: Session, app: FastAPI, pool: dict[str, Person]
) -> None:
    """A filter asking for eligible leads only still keeps opted-out leads, as excluded."""
    response = _create(
        _client(db_session, app, make_user(db_session)),
        filters={**_filters(), "eligible_only": True},
    )

    assert response.json()["lead_count"] == 4
    row = db_session.scalars(
        select(CampaignLead).where(CampaignLead.person_id == pool["opted_out"].id)
    ).one()
    assert row.eligibility_result is EligibilityResult.EXCLUDED
    assert row.exclusion_reason == "opted_out"


def test_excluded_count_equals_the_eligibility_service(
    db_session: Session, app: FastAPI, pool: dict[str, Person]
) -> None:
    """The excluded count equals the people the service's SQL marks ineligible in the pool."""
    expected = db_session.scalar(
        select(func.count())
        .select_from(Person)
        .where(
            Person.id.in_([person.id for person in pool.values()]),
            ineligible_expression(build_context(db_session)),
        )
    )

    body = _create(_client(db_session, app, make_user(db_session))).json()

    assert body["excluded_count"] == expected == 3


def test_create_from_segment_uses_its_saved_filters(
    db_session: Session, app: FastAPI, pool: dict[str, Person]
) -> None:
    """A rep's own segment and a shared segment both work, selecting the segment's leads."""
    rep = make_user(db_session)
    own = make_owned_segment(db_session, rep, filters=_filters())
    shared = make_owned_segment(db_session, make_user(db_session), shared=True, filters=_filters())
    client = _client(db_session, app, rep)

    for segment in (own, shared):
        response = client.post(
            CAMPAIGNS_URL, json={"name": "From segment", "segment_id": str(segment.id)}
        )
        assert response.status_code == 201
        assert response.json()["lead_count"] == 4


def test_private_segment_of_another_rep_answers_404(db_session: Session, app: FastAPI) -> None:
    """Someone else's private segment looks exactly like a missing one."""
    private = make_owned_segment(db_session, make_user(db_session), filters=_filters())
    client = _client(db_session, app, make_user(db_session))

    for segment_id in (private.id, uuid.uuid4()):
        response = client.post(CAMPAIGNS_URL, json={"name": "x", "segment_id": str(segment_id)})
        assert response.status_code == 404


def test_segment_with_stale_filters_answers_422(db_session: Session, app: FastAPI) -> None:
    """Stored filters that no longer validate are refused without echoing them."""
    rep = make_user(db_session)
    stale = make_owned_segment(db_session, rep, filters={"removed_field": [SECRET_TERM]})

    response = _client(db_session, app, rep).post(
        CAMPAIGNS_URL, json={"name": "x", "segment_id": str(stale.id)}
    )

    assert response.status_code == 422
    assert SECRET_TERM not in response.text


@pytest.mark.parametrize(
    "overrides",
    [{"segment_id": str(uuid.uuid4())}, {"filters": None}, {"name": "  "}],
    ids=["both sources", "no source", "blank name"],
)
def test_lead_source_and_name_are_validated(
    db_session: Session, app: FastAPI, overrides: dict[str, object]
) -> None:
    """Both lead sources, none, or a blank name are rejected with 422."""
    response = _create(_client(db_session, app, make_user(db_session)), **overrides)

    assert response.status_code == 422


def test_target_date_in_the_past_is_rejected(db_session: Session, app: FastAPI) -> None:
    """A past target date answers 422; a future one is stored."""
    client = _client(db_session, app, make_user(db_session))
    today = now().date()

    assert _create(client, target_completion_date=str(today - timedelta(days=1))).status_code == 422
    ok = _create(client, target_completion_date=str(today + timedelta(days=30)))
    assert ok.status_code == 201
    assert ok.json()["target_completion_date"] == str(today + timedelta(days=30))


def test_too_many_leads_is_rejected_and_nothing_is_saved(
    db_session: Session, app: FastAPI, pool: dict[str, Person], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A selection over the cap answers 422 and creates no campaign."""
    monkeypatch.setattr(selection, "MAX_CAMPAIGN_LEADS", 3)
    before = db_session.scalar(select(func.count()).select_from(Campaign))

    response = _create(_client(db_session, app, make_user(db_session)))

    assert response.status_code == 422
    assert db_session.scalar(select(func.count()).select_from(Campaign)) == before


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_manager_and_admin_cannot_create_or_submit(
    db_session: Session, app: FastAPI, role: UserRole
) -> None:
    """Only reps create campaigns (owner only); managers and admins get 403 on both writes."""
    client = _client(db_session, app, make_user(db_session, role=role))
    campaign = make_campaign(db_session)

    assert _create(client).status_code == 403
    assert client.post(f"{CAMPAIGNS_URL}/{campaign.id}/submit").status_code == 403


def test_create_writes_one_audit_event_without_lead_data(
    db_session: Session, app: FastAPI, pool: dict[str, Person]
) -> None:
    """campaign.created holds ids and counts only: no name, filter value or email."""
    rep = make_user(db_session)
    body = _create(_client(db_session, app, rep), name=SECRET_TERM).json()

    rows = list(db_session.scalars(select(AuditLog).where(AuditLog.action == "campaign.created")))
    assert len(rows) == 1
    assert rows[0].actor_user_id == rep.id
    assert rows[0].object_id == body["id"]
    assert rows[0].summary == {
        "source": "filters",
        "lead_count": 4,
        "eligible_count": 1,
        "excluded_by_reason": POOL_EXCLUSIONS,
    }
    assert SECRET_TERM not in str(rows[0].summary)
    assert INDUSTRY not in str(rows[0].summary)


def test_submit_moves_a_draft_to_generating(
    db_session: Session, app: FastAPI, pool: dict[str, Person]
) -> None:
    """The owner submits a draft with an eligible lead; a second submit answers 409."""
    client = _client(db_session, app, make_user(db_session))
    campaign_id = _create(client).json()["id"]

    first = client.post(f"{CAMPAIGNS_URL}/{campaign_id}/submit")
    second = client.post(f"{CAMPAIGNS_URL}/{campaign_id}/submit")

    assert first.status_code == 200
    assert first.json()["status"] == CampaignStatus.GENERATING.value
    assert second.status_code == 409


def test_submit_without_an_eligible_lead_answers_422(db_session: Session, app: FastAPI) -> None:
    """A campaign whose leads are all excluded cannot be submitted and stays a draft."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    make_campaign_lead(
        db_session,
        campaign=campaign,
        eligibility_result=EligibilityResult.EXCLUDED,
        exclusion_reason="opted_out",
    )

    response = _client(db_session, app, rep).post(f"{CAMPAIGNS_URL}/{campaign.id}/submit")

    assert response.status_code == 422
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.DRAFT


def test_rep_cannot_see_or_submit_another_reps_campaign(db_session: Session, app: FastAPI) -> None:
    """Another rep's campaign is a 404 for detail and submit, and absent from the list."""
    campaign = make_campaign(db_session, owner=make_user(db_session))
    intruder = _client(db_session, app, make_user(db_session))

    assert intruder.get(f"{CAMPAIGNS_URL}/{campaign.id}").status_code == 404
    assert intruder.post(f"{CAMPAIGNS_URL}/{campaign.id}/submit").status_code == 404
    assert intruder.get(CAMPAIGNS_URL).json()["items"] == []


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_manager_and_admin_read_every_campaign(
    db_session: Session, app: FastAPI, role: UserRole
) -> None:
    """Managers and admins list and open campaigns of any rep (read-only)."""
    campaign = make_campaign(db_session)
    client = _client(db_session, app, make_user(db_session, role=role))

    assert client.get(f"{CAMPAIGNS_URL}/{campaign.id}").status_code == 200
    assert str(campaign.id) in [item["id"] for item in client.get(CAMPAIGNS_URL).json()["items"]]


def test_list_shows_own_campaigns_newest_first_with_counts(
    db_session: Session, app: FastAPI, pool: dict[str, Person]
) -> None:
    """A rep's list holds only their campaigns, newest first, each with its lead counts."""
    client = _client(db_session, app, make_user(db_session))
    older = _create(client, name="Older").json()["id"]
    newer = _create(client, name="Newer").json()["id"]

    items = client.get(CAMPAIGNS_URL).json()["items"]

    assert [item["id"] for item in items] == [newer, older]
    assert items[0]["eligible_count"] == 1
