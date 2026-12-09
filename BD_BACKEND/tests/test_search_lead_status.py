"""Tests for the Leads tab "Lead status" filter and the row fields behind it (T-238).

Needed because the filter must use exactly the existing eligibility rules: "Not eligible" lists
every blocked lead (opted-out ones included) with its reasons, "Running campaign" counts only
campaigns whose status is Running, "Eligible" is neither, and one lead can match two choices.
The Running campaign name must reach only a user who may already see that campaign. Synthetic
leads on a real PostgreSQL; no network.
"""

from datetime import timedelta

from factories.campaigns import make_campaign, make_campaign_lead
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.leads import make_person_email
from factories.search import make_eligible_person
from sqlalchemy.orm import Session

from app.campaigns.models import CampaignStatus, EligibilityResult
from app.compliance.contracts import EligibilityReason
from app.core.clock import now
from app.core.models import RepViewAccess, UserRole
from app.leads.filters import FilterSet, LeadStatus
from app.leads.models import Person
from app.leads.search import search_assigned_leads, search_leads
from app.leads.search_schemas import SearchRow


def _ids(db: Session, status: LeadStatus | None, **filters: object) -> set[str]:
    """The person ids a search with the status filter returns."""
    result = search_leads(db, FilterSet(lead_status=status, **filters), limit=200, offset=0)
    return {str(row.person_id) for row in result.items}


def _row(db: Session, person: Person, **kwargs: object) -> SearchRow:
    """The row of one person from a search that shows every lead."""
    result = search_leads(db, FilterSet(show_opted_out=True), limit=200, offset=0, **kwargs)
    return next(row for row in result.items if row.person_id == person.id)


def _opted_out(db: Session) -> Person:
    """An otherwise eligible lead whose address has an active opt-out."""
    person = make_eligible_person(db)
    make_opt_out(db, email_normalized=make_person_email(db, person=person).normalized_address)
    return person


def _in_campaign(db: Session, person: Person, status: CampaignStatus, **fields: object):
    """Enrol the person as an eligible lead of a new campaign with the given status."""
    campaign = make_campaign(db, status=status, **fields)
    make_campaign_lead(db, campaign=campaign, person=person)
    return campaign


def test_not_eligible_lists_every_blocked_lead_including_opted_out(db_session: Session) -> None:
    """Cooling off, opted out and replied are listed; an eligible lead is not."""
    cooling = make_eligible_person(db_session, last_contacted_at=now() - timedelta(days=3))
    opted_out = _opted_out(db_session)
    replied = make_eligible_person(db_session, replied_at=now())
    clean = make_eligible_person(db_session)

    found = _ids(db_session, LeadStatus.NOT_ELIGIBLE)

    assert {str(p.id) for p in (cooling, opted_out, replied)} <= found
    assert str(clean.id) not in found


def test_rows_carry_every_blocking_reason(db_session: Session) -> None:
    """Replied and cooling off together give both reasons in EligibilityReason order."""
    person = make_eligible_person(
        db_session, replied_at=now(), last_contacted_at=now() - timedelta(days=2)
    )

    assert _row(db_session, person).ineligible_reasons == [
        EligibilityReason.REPLIED,
        EligibilityReason.COOLING_OFF,
    ]
    assert _row(db_session, make_eligible_person(db_session)).ineligible_reasons == []


def test_running_campaign_counts_only_running_status(db_session: Session) -> None:
    """Running counts; paused, waiting for approval and approved do not; excluded leads do not."""
    running = make_eligible_person(db_session)
    _in_campaign(db_session, running, CampaignStatus.RUNNING)
    others = [make_eligible_person(db_session) for _ in range(3)]
    for person, status in zip(
        others,
        (CampaignStatus.PAUSED, CampaignStatus.WAITING_FOR_APPROVAL, CampaignStatus.APPROVED),
        strict=True,
    ):
        _in_campaign(db_session, person, status)
    excluded = make_eligible_person(db_session)
    campaign = make_campaign(db_session, status=CampaignStatus.RUNNING)
    make_campaign_lead(
        db_session,
        campaign=campaign,
        person=excluded,
        eligibility_result=EligibilityResult.EXCLUDED,
        exclusion_reason="opted_out",
    )

    assert _ids(db_session, LeadStatus.RUNNING_CAMPAIGN) == {str(running.id)}


def test_a_lead_can_match_not_eligible_and_running_but_not_eligible(db_session: Session) -> None:
    """Cooling off and in a Running campaign: under both filters, never under Eligible."""
    both = make_eligible_person(db_session, last_contacted_at=now() - timedelta(days=5))
    _in_campaign(db_session, both, CampaignStatus.RUNNING)
    running_only = make_eligible_person(db_session)
    _in_campaign(db_session, running_only, CampaignStatus.RUNNING)
    free = make_eligible_person(db_session)

    assert str(both.id) in _ids(db_session, LeadStatus.NOT_ELIGIBLE)
    assert str(both.id) in _ids(db_session, LeadStatus.RUNNING_CAMPAIGN)
    eligible = _ids(db_session, LeadStatus.ELIGIBLE)
    assert str(free.id) in eligible
    assert not {str(both.id), str(running_only.id)} & eligible


def test_no_status_changes_nothing_and_combines_with_other_filters(db_session: Session) -> None:
    """Without the filter every lead shows; with it the other filters still narrow the result."""
    person = make_eligible_person(db_session)
    assert str(person.id) in _ids(db_session, None)
    assert _ids(db_session, LeadStatus.ELIGIBLE, titles=["no such title"]) == set()


def test_assigned_view_applies_the_status_to_the_actors_leads_only(db_session: Session) -> None:
    """In the Assigned view the filter narrows the rep's own leads; others never appear."""
    rep = make_user(db_session)
    recent = now() - timedelta(days=2)
    mine = make_eligible_person(db_session, owner_id=rep.id, last_contacted_at=recent)
    mine_free = make_eligible_person(db_session, owner_id=rep.id)
    theirs = make_eligible_person(db_session, last_contacted_at=recent)

    result = search_assigned_leads(
        db_session,
        rep,
        FilterSet(lead_status=LeadStatus.NOT_ELIGIBLE),
        status="all",
        limit=200,
        offset=0,
    )

    ids = {row.person_id for row in result.items}
    assert ids == {mine.id}
    assert mine_free.id not in ids and theirs.id not in ids


def test_running_campaign_name_follows_campaign_visibility(db_session: Session) -> None:
    """Admin, owner and a granted rep see the name; another rep sees the lead without it."""
    owner = make_user(db_session)
    other_rep = make_user(db_session)
    granted = make_user(db_session)
    db_session.add(RepViewAccess(viewer_id=granted.id, target_id=owner.id))
    db_session.flush()
    admin = make_user(db_session, role=UserRole.ADMIN)
    person = make_eligible_person(db_session)
    campaign = _in_campaign(db_session, person, CampaignStatus.RUNNING, owner=owner, name="Spring")

    for viewer in (admin, owner, granted):
        row = _row(db_session, person, actor=viewer)
        assert (row.in_running_campaign, row.running_campaign_name) == (True, "Spring")
        assert row.running_campaign_id == campaign.id
    hidden = _row(db_session, person, actor=other_rep)
    assert hidden.in_running_campaign is True  # still listed under Running campaign
    assert hidden.running_campaign_name is None and hidden.running_campaign_id is None
    assert _row(db_session, person).running_campaign_name is None  # no actor: no name
