"""Tests of message planning on a real PostgreSQL (M5-A4).

Needed because planning is the step that fills the send queue: it must create exactly three
messages per eligible approved lead, pick one clear work address, use the right mailbox, skip (and
count) leads that cannot be emailed, and be safe to run twice (D-082, D-072, D-002, D-013).
Data is synthetic; time comes from core.clock.now().
"""

import uuid
from datetime import time
from zoneinfo import ZoneInfo

import pytest
from factories.campaigns import make_campaign
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.leads import make_person_email
from factories.outreach import make_mailbox, make_startable_campaign
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import (
    Campaign,
    CampaignLead,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.content.models import EmailStructureStep
from app.leads.models import EmailType, Person, PersonEmail
from app.outreach.calendar import follow_up_due
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.planning import (
    SKIP_INELIGIBLE,
    SKIP_NO_USABLE_EMAIL,
    AmbiguousMailboxError,
    NoMailboxError,
    idempotency_key,
    pick_address,
    plan_messages,
    resolve_campaign_mailbox,
)

INDIA = ZoneInfo("Asia/Kolkata")  # the default zone of a lead with no zone and no country


def _messages(db: Session, campaign: Campaign) -> list[OutreachMessage]:
    """Every queue row of the campaign."""
    return list(
        db.scalars(select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id))
    )


def _person_of(db: Session, campaign: Campaign):
    """The person of the campaign's first lead."""
    lead = db.scalars(select(CampaignLead).where(CampaignLead.campaign_id == campaign.id)).first()
    return lead.person_id


def _address(**fields: object) -> PersonEmail:
    """An unsaved address with the given type and flags (for the pure address rule)."""
    base: dict[str, object] = {
        "address": "a@acme.example",
        "normalized_address": "a@acme.example",
        "type": EmailType.WORK,
        "is_primary": False,
        "is_invalid": False,
    }
    return PersonEmail(**{**base, **fields})


# --- pick_address (decision 6) ---


def test_pick_address_prefers_the_single_primary_work_address() -> None:
    """One usable primary address wins even when other usable addresses exist."""
    primary = _address(is_primary=True)
    assert pick_address([_address(), primary]) is primary


def test_pick_address_takes_the_only_usable_address_without_a_primary() -> None:
    """With no primary, a single usable work address is used."""
    only = _address()
    assert pick_address([only]) is only


def test_pick_address_refuses_to_guess_between_several() -> None:
    """Two usable addresses and no primary, or two primaries, give no clear choice (None)."""
    assert pick_address([_address(), _address()]) is None
    assert pick_address([_address(is_primary=True), _address(is_primary=True)]) is None


def test_pick_address_ignores_personal_and_invalid_addresses() -> None:
    """A personal address or one marked invalid is never used (D-072, D-073)."""
    assert pick_address([_address(type=EmailType.PERSONAL, is_primary=True)]) is None
    assert pick_address([_address(is_invalid=True, is_primary=True)]) is None


# --- resolve_campaign_mailbox (decision 5) ---


def test_mailbox_is_the_campaigns_own_when_set(db_session: Session) -> None:
    """A mailbox named on the campaign wins over the owner's own."""
    owner = make_user(db_session)
    named = make_mailbox(db_session)
    make_mailbox(db_session, owner=owner)
    campaign = make_campaign(db_session, owner=owner, mailbox_id=named.id)
    assert resolve_campaign_mailbox(db_session, campaign).id == named.id


def test_mailbox_defaults_to_the_owners_single_active_mailbox(db_session: Session) -> None:
    """No mailbox on the campaign: the owner's only active mailbox is used (D-013)."""
    owner = make_user(db_session)
    own = make_mailbox(db_session, owner=owner)
    make_mailbox(db_session, owner=owner, is_active=False)  # inactive ones are not candidates
    campaign = make_campaign(db_session, owner=owner)
    assert resolve_campaign_mailbox(db_session, campaign).id == own.id


def test_mailbox_missing_inactive_or_ambiguous_is_refused(db_session: Session) -> None:
    """No mailbox, an inactive named one, or two active owned ones raise instead of guessing."""
    owner = make_user(db_session)
    with pytest.raises(NoMailboxError):
        resolve_campaign_mailbox(db_session, make_campaign(db_session, owner=owner))
    inactive = make_mailbox(db_session, is_active=False)
    with pytest.raises(NoMailboxError):
        resolve_campaign_mailbox(
            db_session, make_campaign(db_session, owner=owner, mailbox_id=inactive.id)
        )
    make_mailbox(db_session, owner=owner)
    make_mailbox(db_session, owner=owner)
    with pytest.raises(AmbiguousMailboxError):
        resolve_campaign_mailbox(db_session, make_campaign(db_session, owner=owner))


# --- plan_messages ---


def test_plan_creates_three_planned_messages_per_lead(db_session: Session) -> None:
    """Each approved lead gets one planned row per email, on the resolved mailbox and address."""
    campaign = make_startable_campaign(db_session, leads=2)
    mailbox = resolve_campaign_mailbox(db_session, campaign)
    result = plan_messages(db_session, campaign, mailbox)
    rows = _messages(db_session, campaign)
    assert (result.planned_leads, result.created_messages, result.skipped) == (2, 6, {})
    assert len(rows) == 6
    assert {r.status for r in rows} == {OutreachMessageStatus.PLANNED}
    assert {r.mailbox_id for r in rows} == {mailbox.id}
    assert all(r.idempotency_key == f"draft:{r.draft_id}" for r in rows)
    assert all(r.scheduled_for is None and r.attempts == 0 for r in rows)


def test_plan_sets_step_one_to_now_and_follow_ups_relative_to_the_previous_step(
    db_session: Session,
) -> None:
    """Step 1 planned for start; step 2 is +3 days after step 1 and step 3 is +7 days after
    step 2 ("0,3,7" = days 0, 3, 10; weekend -> Mon, D-082, T-358)."""
    campaign = make_startable_campaign(db_session)
    plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    by_step = {
        db_session.get(EmailDraft, r.draft_id).step: r.planned_for
        for r in _messages(db_session, campaign)
    }
    start = by_step[EmailStructureStep.FIRST_EMAIL]
    second = by_step[EmailStructureStep.FOLLOW_UP_1]
    assert second == follow_up_due(start, 3, INDIA, time(9, 0))
    assert by_step[EmailStructureStep.FOLLOW_UP_2] == follow_up_due(second, 7, INDIA, time(9, 0))
    assert start < by_step[EmailStructureStep.FOLLOW_UP_1] < by_step[EmailStructureStep.FOLLOW_UP_2]


def test_plan_twice_creates_nothing_new(db_session: Session) -> None:
    """A second run adds no rows and still reports the leads as planned (idempotent)."""
    campaign = make_startable_campaign(db_session)
    mailbox = resolve_campaign_mailbox(db_session, campaign)
    plan_messages(db_session, campaign, mailbox)
    again = plan_messages(db_session, campaign, mailbox)
    assert (again.planned_leads, again.created_messages) == (1, 0)
    assert len(_messages(db_session, campaign)) == 3


def test_plan_fills_in_a_missing_message_without_duplicating_the_others(
    db_session: Session,
) -> None:
    """If one row of a lead is missing (a crashed run), only that row is created."""
    campaign = make_startable_campaign(db_session)
    mailbox = resolve_campaign_mailbox(db_session, campaign)
    plan_messages(db_session, campaign, mailbox)
    victim = _messages(db_session, campaign)[0]
    db_session.delete(victim)
    db_session.flush()
    again = plan_messages(db_session, campaign, mailbox)
    assert again.created_messages == 1
    assert len(_messages(db_session, campaign)) == 3


def test_plan_only_uses_approved_sequences(db_session: Session) -> None:
    """A sequence that is not approved (here rejected) gets no messages."""
    campaign = make_startable_campaign(db_session, leads=2)
    sequence = db_session.scalars(select(EmailSequence)).first()
    sequence.status = SequenceStatus.REJECTED
    db_session.flush()
    result = plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    assert (result.planned_leads, result.created_messages) == (1, 3)


def test_plan_skips_and_counts_a_lead_with_no_usable_address(db_session: Session) -> None:
    """A lead whose only address is personal is skipped with no_usable_email, not planned."""
    campaign = make_startable_campaign(db_session, leads=2)
    person_id = _person_of(db_session, campaign)
    for email in db_session.scalars(select(PersonEmail).where(PersonEmail.person_id == person_id)):
        email.type = EmailType.PERSONAL
    db_session.flush()
    result = plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    assert (result.planned_leads, result.created_messages) == (1, 3)
    assert result.skipped == {SKIP_NO_USABLE_EMAIL: 1}


def test_plan_skips_two_unmarked_work_addresses(db_session: Session) -> None:
    """Several usable addresses with no primary are never guessed between."""
    campaign = make_startable_campaign(db_session)
    person_id = _person_of(db_session, campaign)
    for email in db_session.scalars(select(PersonEmail).where(PersonEmail.person_id == person_id)):
        email.is_primary = False
    db_session.flush()
    make_person_email(db_session, person=db_session.get(Person, person_id))
    make_person_email(db_session, person=db_session.get(Person, person_id))
    result = plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    assert (result.planned_leads, result.skipped) == (0, {SKIP_NO_USABLE_EMAIL: 1})


def test_plan_skips_a_lead_that_opted_out_since_approval(db_session: Session) -> None:
    """The eligibility service is re-run at start: an opted-out address means no messages."""
    campaign = make_startable_campaign(db_session)
    person_id = _person_of(db_session, campaign)
    address = db_session.scalars(
        select(PersonEmail).where(PersonEmail.person_id == person_id)
    ).one()
    make_opt_out(db_session, email_normalized=address.normalized_address)
    result = plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    assert (result.planned_leads, result.created_messages) == (0, 0)
    assert result.skipped == {SKIP_INELIGIBLE: 1}
    assert _messages(db_session, campaign) == []


def test_idempotency_key_is_one_per_draft() -> None:
    """The key is derived from the draft id, so a draft can never have two queue rows."""
    draft_id = uuid.uuid4()
    assert idempotency_key(draft_id) == idempotency_key(draft_id) == f"draft:{draft_id}"
