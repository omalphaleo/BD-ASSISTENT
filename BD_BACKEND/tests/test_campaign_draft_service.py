"""Tests for the draft job's service, campaigns.drafting.run_draft, on a real PostgreSQL (M4-B3).

Needed because the draft job is the state machine of a campaign: pass or warning goes to Ready,
a failed check triggers exactly one regeneration and then Needs attention, a provider outage
writes nothing and stays retryable, a repeated run changes nothing, and the campaign moves to
awaiting review only when its last sequence is done. Only a scripted fake engine is used (never
Gemini); all leads are synthetic.
"""

import dataclasses
import uuid

import pytest
from factories.campaigns import (
    FakeDraftingEngine,
    make_campaign,
    make_campaign_lead,
    make_email_sequence,
    make_generating_sequence,
)
from factories.core import make_user
from factories.leads import make_company, make_person, make_person_email, make_person_phone
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.adapter import AiInvalidOutputError, AiUnavailableError
from app.ai.contracts import CheckStatus as EngineStatus
from app.campaigns.drafting import build_lead_facts, build_rep_signature, run_draft
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    CheckStatus,
    DraftValidationStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
    ValidationResult,
)

PASSED, WARNING, FAILED = EngineStatus.PASSED, EngineStatus.WARNING, EngineStatus.FAILED


def _drafts(session: Session, sequence: EmailSequence) -> list[EmailDraft]:
    """The sequence's stored drafts (first email, follow-up 1, follow-up 2)."""
    return list(session.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)))


def _result_count(session: Session) -> int:
    """How many validation results exist in total."""
    return session.scalar(select(func.count()).select_from(ValidationResult)) or 0


def _campaign_of(session: Session, sequence: EmailSequence) -> Campaign:
    """The campaign a sequence belongs to."""
    lead = session.get(CampaignLead, sequence.campaign_lead_id)
    assert lead is not None
    campaign = session.get(Campaign, lead.campaign_id)
    assert campaign is not None
    return campaign


def test_passing_sequence_becomes_ready_and_is_fully_stored(db_session: Session) -> None:
    """All checks pass: sequence Ready, three drafts, nine results each, guidance stored."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine()

    status = run_draft(db_session, sequence.id, engine)

    assert status is SequenceStatus.READY
    drafts = _drafts(db_session, sequence)
    assert len(drafts) == 3
    assert {draft.validation_status for draft in drafts} == {DraftValidationStatus.PASSED}
    assert _result_count(db_session) == 27
    db_session.refresh(sequence)
    assert sequence.guidance == {
        "voice_tone": "warm",
        "size_profile": "small",
        "industry_profile": "software",
    }
    assert sequence.knowledge_item_ids == [str(engine.knowledge_item_id)]
    assert len(engine.draft_requests) == 1


def test_the_used_knowledge_items_are_stored_apart_from_the_supplied_ones(
    db_session: Session,
) -> None:
    """The supplied ids stay in knowledge_item_ids; the used ones go to their own column (T-618)."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine()
    engine.used_knowledge_item_ids = (engine.knowledge_item_id,)

    run_draft(db_session, sequence.id, engine)

    db_session.refresh(sequence)
    assert sequence.knowledge_item_ids == [str(engine.knowledge_item_id)]
    assert sequence.used_knowledge_item_ids == [str(engine.knowledge_item_id)]


def test_a_draft_that_used_nothing_stores_an_empty_used_list(db_session: Session) -> None:
    """No used items: the column holds an empty list, never NULL."""
    sequence = make_generating_sequence(db_session)

    run_draft(db_session, sequence.id, FakeDraftingEngine())

    db_session.refresh(sequence)
    assert sequence.used_knowledge_item_ids == []


def test_warning_goes_to_ready_with_the_warning_kept(db_session: Session) -> None:
    """A warning still reaches review: Ready, with the warning stored for the screen."""
    sequence = make_generating_sequence(db_session)

    status = run_draft(db_session, sequence.id, FakeDraftingEngine(attempt_statuses=[WARNING]))

    assert status is SequenceStatus.READY
    assert {d.validation_status for d in _drafts(db_session, sequence)} == {
        DraftValidationStatus.WARNING
    }
    warnings = db_session.scalars(
        select(ValidationResult).where(ValidationResult.status == CheckStatus.WARNING)
    ).all()
    assert len(warnings) == 3


def test_failed_check_regenerates_once_and_then_passes(db_session: Session) -> None:
    """Fail then pass: the engine drafts twice and the sequence ends Ready with passed drafts."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine(attempt_statuses=[FAILED, PASSED])

    status = run_draft(db_session, sequence.id, engine)

    assert status is SequenceStatus.READY
    assert len(engine.draft_requests) == 2
    assert {d.validation_status for d in _drafts(db_session, sequence)} == {
        DraftValidationStatus.PASSED
    }


def test_failing_twice_needs_attention_and_keeps_the_drafts(db_session: Session) -> None:
    """Fail twice: exactly two drafting calls, Needs attention, failing results stored."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine(attempt_statuses=[FAILED])

    status = run_draft(db_session, sequence.id, engine)

    assert status is SequenceStatus.NEEDS_ATTENTION
    assert len(engine.draft_requests) == 2  # never a third try
    assert {d.validation_status for d in _drafts(db_session, sequence)} == {
        DraftValidationStatus.FAILED
    }
    failed = db_session.scalars(
        select(ValidationResult).where(ValidationResult.status == CheckStatus.FAILED)
    ).all()
    assert len(failed) == 3
    assert all(result.message for result in failed)


def test_invalid_output_once_then_good_becomes_ready(db_session: Session) -> None:
    """Unusable output counts as a failed try; the one regeneration succeeds."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine(draft_script=[AiInvalidOutputError()])

    status = run_draft(db_session, sequence.id, engine)

    assert status is SequenceStatus.READY
    assert len(engine.draft_requests) == 2


def test_invalid_output_twice_needs_attention_with_no_drafts(db_session: Session) -> None:
    """Unusable output twice: Needs attention and no draft or result rows at all."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine(draft_script=[AiInvalidOutputError(), AiInvalidOutputError()])

    status = run_draft(db_session, sequence.id, engine)

    assert status is SequenceStatus.NEEDS_ATTENTION
    assert _drafts(db_session, sequence) == []
    assert _result_count(db_session) == 0


def test_provider_outage_writes_nothing_and_stays_generating(db_session: Session) -> None:
    """AiUnavailableError propagates for the queue's retry; the sequence stays Generating."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine(draft_script=[AiUnavailableError()])

    with pytest.raises(AiUnavailableError):
        run_draft(db_session, sequence.id, engine)

    db_session.refresh(sequence)
    assert sequence.status is SequenceStatus.GENERATING
    assert _drafts(db_session, sequence) == []
    assert sequence.guidance is None


def test_outage_on_the_regeneration_keeps_the_sequence_generating(db_session: Session) -> None:
    """Fail, then the provider goes down: nothing from the first try is stored either."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine(
        draft_script=[None, AiUnavailableError()], attempt_statuses=[FAILED]
    )

    with pytest.raises(AiUnavailableError):
        run_draft(db_session, sequence.id, engine)

    db_session.refresh(sequence)
    assert sequence.status is SequenceStatus.GENERATING
    assert _drafts(db_session, sequence) == []


def test_running_again_changes_nothing(db_session: Session) -> None:
    """A finished sequence is skipped: no second engine call, no duplicate rows."""
    sequence = make_generating_sequence(db_session)
    engine = FakeDraftingEngine()
    run_draft(db_session, sequence.id, engine)

    second = run_draft(db_session, sequence.id, engine)

    assert second is None
    assert len(engine.draft_requests) == 1
    assert len(_drafts(db_session, sequence)) == 3
    assert _result_count(db_session) == 27


def test_rewrite_replaces_old_drafts_instead_of_duplicating(db_session: Session) -> None:
    """A sequence put back to Generating (as after a crash) is rewritten cleanly, not doubled."""
    sequence = make_generating_sequence(db_session)
    run_draft(db_session, sequence.id, FakeDraftingEngine())
    sequence.status = SequenceStatus.GENERATING
    _campaign_of(db_session, sequence).status = CampaignStatus.GENERATING
    db_session.commit()

    run_draft(db_session, sequence.id, FakeDraftingEngine())

    assert len(_drafts(db_session, sequence)) == 3
    assert _result_count(db_session) == 27


def test_campaign_awaits_review_only_after_the_last_sequence(db_session: Session) -> None:
    """Two sequences: the campaign stays Generating after the first and moves after the second."""
    first = make_generating_sequence(db_session)
    campaign = _campaign_of(db_session, first)
    second = make_generating_sequence(db_session, campaign=campaign)
    engine = FakeDraftingEngine()

    run_draft(db_session, first.id, engine)
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.GENERATING

    run_draft(db_session, second.id, engine)
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.AWAITING_REVIEW


def test_needs_attention_still_lets_the_campaign_move_on(db_session: Session) -> None:
    """A sequence that needs attention has left Generating, so it does not hold the campaign."""
    sequence = make_generating_sequence(db_session)
    campaign = _campaign_of(db_session, sequence)

    run_draft(db_session, sequence.id, FakeDraftingEngine(attempt_statuses=[FAILED]))

    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.AWAITING_REVIEW


def test_sequence_of_a_non_generating_campaign_is_skipped(db_session: Session) -> None:
    """A cancelled (or otherwise not generating) campaign gets no drafting."""
    campaign = make_campaign(db_session, status=CampaignStatus.CANCELLED)
    sequence = make_generating_sequence(db_session, campaign=campaign)
    engine = FakeDraftingEngine()

    assert run_draft(db_session, sequence.id, engine) is None
    assert engine.draft_requests == []


def test_unknown_sequence_is_skipped(db_session: Session) -> None:
    """A job for a sequence that no longer exists (an erased lead) does nothing."""
    assert run_draft(db_session, uuid.uuid4(), FakeDraftingEngine()) is None


def test_engine_receives_no_contact_detail(db_session: Session) -> None:
    """Even a person with email, phone and LinkedIn reaches the engine as facts only."""
    company = make_company(db_session, industry="Software", employee_count=40)
    person = make_person(
        db_session,
        company_id=company.id,
        linkedin_url="https://linkedin.example/in/secret-handle",
    )
    email = make_person_email(db_session, person=person)
    phone = make_person_phone(db_session, person=person)
    owner = make_user(db_session, email="ada.lovelace@example.com")
    campaign = make_campaign(db_session, owner=owner, status=CampaignStatus.GENERATING)
    lead = make_campaign_lead(db_session, campaign=campaign, person=person)
    sequence = make_email_sequence(db_session, campaign_lead=lead)
    db_session.commit()
    engine = FakeDraftingEngine()

    run_draft(db_session, sequence.id, engine)

    request = engine.draft_requests[0]
    sent = repr(request.lead) + repr(request.rep)
    assert email.address not in sent
    assert phone.number not in sent
    assert "secret-handle" not in sent
    assert {f.name for f in dataclasses.fields(request.lead)}.isdisjoint(
        {"email", "phone", "linkedin_url"}
    )
    assert request.rep.name == "Ada Lovelace"


def test_lead_facts_are_built_from_person_and_company(db_session: Session) -> None:
    """Facts carry name, role, place and company data; a lead without a company still works."""
    company = make_company(db_session, industry="Software", employee_count=40)
    person = make_person(
        db_session, company_id=company.id, title="CTO", city="Austin", state="TX", country="US"
    )

    facts = build_lead_facts(person, company)
    bare = build_lead_facts(make_person(db_session), None)

    assert (facts.job_title, facts.location, facts.company_name) == (
        "CTO",
        "Austin, TX, US",
        company.name,
    )
    assert (facts.industry, facts.employee_count) == ("Software", 40)
    assert (bare.company_name, bare.location, bare.technologies) == (None, None, ())


def test_rep_signature_placeholder_comes_from_the_email(db_session: Session) -> None:
    """Until profiles exist the name is the email's local part, title-cased, and nothing else."""
    signature = build_rep_signature(make_user(db_session, email="grace.hopper@example.com"))

    assert signature.name == "Grace Hopper"
    assert (signature.title, signature.phone, signature.company_line) == (None, None, "Alphaleo")
