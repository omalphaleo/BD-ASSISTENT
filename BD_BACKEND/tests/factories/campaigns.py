"""Test factories for the campaigns tables: campaigns, selected leads, sequences, drafts, checks.

Needed so tests build a valid campaign chain in one line (M1 task B11). Each factory creates its
required parent rows when none is passed (a user, a person, a campaign, ...), accepts overrides
for any column, and gives every call unique defaults. All data is synthetic.
"""

import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy.orm import Session

from app.ai import contracts
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    CheckStatus,
    DraftValidationStatus,
    EligibilityResult,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
    ValidationResult,
    ValidatorCheck,
)
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.core.models import User
from app.leads.models import Person
from factories.common import next_number, persist
from factories.core import make_user
from factories.leads import make_company, make_person

# The D-082 default timing (follow-ups on business days 3 and 7) stored on every campaign.
DEFAULT_SEQUENCE_CONFIG = {"follow_up_1_business_day": 3, "follow_up_2_business_day": 7}
# Campaign statuses in which a campaign has already passed admin review (T-211).
SIGNED_OFF_BY_DEFAULT = (
    CampaignStatus.AWAITING_REVIEW,
    CampaignStatus.APPROVED,
    CampaignStatus.RUNNING,
    CampaignStatus.PAUSED,
    CampaignStatus.COMPLETED,
)


def make_campaign(session: Session, *, owner: User | None = None, **overrides: object) -> Campaign:
    """Insert a draft campaign owned by the given user (a new rep if none is given)."""
    fields: dict[str, object] = {
        "name": f"Campaign {next_number()}",
        "owner_id": (owner or make_user(session)).id,
        "sequence_config": dict(DEFAULT_SEQUENCE_CONFIG),
    }
    merged = {**fields, **overrides}
    # Review-stage campaigns start admin-signed-off (T-211) so the existing review tests keep
    # exercising the rep's own rules; a gate test passes drafts_approved_at=None to remove it.
    if "drafts_approved_at" not in overrides and merged.get("status") in SIGNED_OFF_BY_DEFAULT:
        merged["drafts_approved_at"] = now()
    return persist(session, Campaign(**merged))


def make_campaign_lead(
    session: Session,
    *,
    campaign: Campaign | None = None,
    person: Person | None = None,
    **overrides: object,
) -> CampaignLead:
    """Insert an eligible lead for the campaign (new campaign and person if none are given)."""
    fields: dict[str, object] = {
        "campaign_id": (campaign or make_campaign(session)).id,
        "person_id": (person or make_person(session)).id,
        "eligibility_result": EligibilityResult.ELIGIBLE,
    }
    return persist(session, CampaignLead(**{**fields, **overrides}))


def make_email_sequence(
    session: Session, *, campaign_lead: CampaignLead | None = None, **overrides: object
) -> EmailSequence:
    """Insert a generating sequence for the campaign lead (a new lead if none is given)."""
    fields: dict[str, object] = {
        "campaign_lead_id": (campaign_lead or make_campaign_lead(session)).id
    }
    return persist(session, EmailSequence(**{**fields, **overrides}))


def make_email_draft(
    session: Session, *, sequence: EmailSequence | None = None, **overrides: object
) -> EmailDraft:
    """Insert the first-email draft of the sequence (a new sequence if none is given)."""
    fields: dict[str, object] = {
        "sequence_id": (sequence or make_email_sequence(session)).id,
        "step": EmailStructureStep.FIRST_EMAIL,
    }
    return persist(session, EmailDraft(**{**fields, **overrides}))


def make_validation_result(
    session: Session, *, draft: EmailDraft | None = None, **overrides: object
) -> ValidationResult:
    """Insert a passed length check for the draft (a new draft if none is given)."""
    fields: dict[str, object] = {
        "draft_id": (draft or make_email_draft(session)).id,
        "check_id": ValidatorCheck.LENGTH_LIMITS,
        "status": CheckStatus.PASSED,
    }
    return persist(session, ValidationResult(**{**fields, **overrides}))


def make_generating_sequence(
    session: Session, *, campaign: Campaign | None = None, owner: User | None = None
) -> EmailSequence:
    """Insert a generating sequence for a new eligible lead of a generating campaign.

    The rows are committed (released from the test's savepoint) so a rollback inside the code
    under test, such as the one after a provider outage, cannot undo the setup.
    """
    campaign = campaign or make_campaign(session, owner=owner, status=CampaignStatus.GENERATING)
    company = make_company(session, industry="Software", employee_count=120)
    person = make_person(
        session, company_id=company.id, title="CTO", city="Austin", country="United States"
    )
    lead = make_campaign_lead(session, campaign=campaign, person=person)
    sequence = make_email_sequence(session, campaign_lead=lead)
    session.commit()
    return sequence


def make_reviewable_sequence(
    session: Session,
    *,
    campaign: Campaign | None = None,
    owner: User | None = None,
    status: SequenceStatus = SequenceStatus.READY,
    draft_status: DraftValidationStatus = DraftValidationStatus.PASSED,
) -> EmailSequence:
    """Insert a drafted sequence for review: three drafts, one stored check result each.

    The campaign is awaiting review unless one is passed. `draft_status` is the stored result of
    every draft (and of its first check), so a test chooses a clean, warning or failed sequence.
    """
    campaign = campaign or make_campaign(
        session, owner=owner, status=CampaignStatus.AWAITING_REVIEW
    )
    company = make_company(session, industry="Software", employee_count=120)
    person = make_person(session, company_id=company.id, first_name="Ada", title="CTO")
    lead = make_campaign_lead(session, campaign=campaign, person=person)
    sequence = make_email_sequence(
        session,
        campaign_lead=lead,
        status=status,
        guidance={"voice_tone": "warm", "size_profile": "mid-market", "industry_profile": "IT"},
        knowledge_item_ids=[str(uuid.uuid4())],
    )
    steps = (
        EmailStructureStep.FIRST_EMAIL,
        EmailStructureStep.FOLLOW_UP_1,
        EmailStructureStep.FOLLOW_UP_2,
    )
    for number, step in enumerate(steps, start=1):
        sections = {"opening": f"Opening {number}"}
        if number == 1:
            sections["subject"] = "A subject"
        draft = make_email_draft(
            session,
            sequence=sequence,
            step=step,
            ai_sections=sections,
            subject="A subject" if number == 1 else None,
            body=f"Hi Ada, Opening {number}",
            validation_status=draft_status,
        )
        make_validation_result(
            session,
            draft=draft,
            check_id=ValidatorCheck.REQUIRED_SECTIONS,
            status=CheckStatus(draft_status.value),
        )
    return sequence


class RecordingSequenceQueue:
    """Stands in for the Procrastinate defer: records the sequence ids it was asked to queue."""

    def __init__(self) -> None:
        self.calls: list[list[uuid.UUID]] = []
        self.feedbacks: list[str | None] = []  # the regenerate feedback of each call (M4-B4)

    def __call__(self, sequence_ids: Sequence[uuid.UUID], feedback: str | None = None) -> int:
        """Record the call (and its feedback) and report every sequence as queued."""
        self.calls.append(list(sequence_ids))
        self.feedbacks.append(feedback)
        return len(sequence_ids)

    @property
    def queued(self) -> list[uuid.UUID]:
        """Every sequence id queued so far, in order."""
        return [sequence_id for call in self.calls for sequence_id in call]


# The AI-written sections the fake engine accepts for an edit; everything else counts as fixed.
FAKE_AI_SECTIONS = frozenset({"subject", "opening", "relevance"})


class FakeDraftingEngine:
    """A deterministic DraftingEngine for W2 tests; the real engine is W1's and never runs here.

    Args:
        draft_script: One entry per draft_sequence call, in order: an exception to raise (for
            example AiUnavailableError) or None for a normal answer. Calls past the end succeed.
        attempt_statuses: The worst check status of each successful draft, in order; the last
            one repeats. (FAILED, PASSED) means "fails once, passes after the regeneration".
    """

    def __init__(
        self,
        *,
        draft_script: Sequence[Exception | None] = (),
        attempt_statuses: Sequence[contracts.CheckStatus] = (contracts.CheckStatus.PASSED,),
    ) -> None:
        self._draft_script = list(draft_script)
        self._attempt_statuses = list(attempt_statuses)
        self._successful_drafts = -1
        self.draft_requests: list[contracts.DraftRequest] = []
        self.validation_requests: list[contracts.ValidationRequest] = []
        self.knowledge_item_id = uuid.uuid4()
        # Items the fake draft reports as used (T-618); empty unless a test sets it.
        self.used_knowledge_item_ids: tuple[uuid.UUID, ...] = ()
        # Review tests (M4-B4): people the eligibility re-check (check 9) reports as ineligible.
        self.ineligible_person_ids: set[uuid.UUID] = set()
        # Ignore tests (T-347): checks that always come back failed, besides check 1 and 9.
        self.failing_checks: set[contracts.ValidatorCheck] = set()

    def draft_sequence(
        self, session: Session, request: contracts.DraftRequest
    ) -> contracts.DraftedSequence:
        """Return three synthetic emails, or raise the scripted exception."""
        self.draft_requests.append(request)
        scripted = self._draft_script.pop(0) if self._draft_script else None
        if scripted is not None:
            raise scripted
        self._successful_drafts += 1
        first_name = request.lead.first_name
        emails = tuple(
            contracts.DraftedEmail(
                step=step,
                subject=f"Subject {step}",
                ai_sections={"opening": f"Opening {step} for {first_name}"},
                body=f"Hi {first_name}, body {step}",
            )
            for step in range(1, contracts.SEQUENCE_LENGTH + 1)
        )
        return contracts.DraftedSequence(
            emails=emails,
            knowledge_item_ids=(self.knowledge_item_id,),
            guidance=contracts.GuidanceSummary("warm", "small", "software"),
            used_knowledge_item_ids=self.used_knowledge_item_ids,
        )

    def render_email(
        self,
        session: Session,
        step: int,
        ai_sections: Mapping[str, str],
        lead: contracts.LeadFacts,
        rep: contracts.RepSignature,
    ) -> contracts.DraftedEmail:
        """Rebuild one email like the real composer: refuse fixed or unknown sections.

        Only FAKE_AI_SECTIONS are editable; anything else (a fixed section such as "signature")
        raises ValueError, as compose_email does. The body is a synthetic greeting plus the
        AI sections, never real composer output.
        """
        unknown = sorted(set(ai_sections) - FAKE_AI_SECTIONS)
        if unknown:
            raise ValueError(f"Sections not editable for this email: {', '.join(unknown)}")
        cleaned = {name: text.strip() for name, text in ai_sections.items()}
        subject = " ".join(cleaned.get("subject", "").split())
        parts = [text for name, text in cleaned.items() if name != "subject" and text]
        body = " ".join([f"Hi {lead.first_name},", *parts])
        return contracts.DraftedEmail(step=step, subject=subject, ai_sections=cleaned, body=body)

    def assist_email(
        self, session: Session, request: contracts.EmailAssistRequest
    ) -> contracts.EmailAssistResult:
        """Return deterministic edits for the requested target fields."""
        unknown = sorted(set(request.target_fields) - FAKE_AI_SECTIONS)
        if unknown:
            raise ValueError(f"Sections not editable for this email: {', '.join(unknown)}")
        return contracts.EmailAssistResult(
            reply=f"Updated {', '.join(request.target_fields)} for step {request.step}.",
            suggested_sections={
                name: (
                    f"{request.current_sections.get(name, '').strip()} ({request.instruction})"
                ).strip()
                for name in request.target_fields
            },
        )

    def validate_email(
        self, session: Session, request: contracts.ValidationRequest
    ) -> list[contracts.CheckOutcome]:
        """Return the nine checks, all passed except the first, which has the attempt's status."""
        self.validation_requests.append(request)
        index = min(self._successful_drafts, len(self._attempt_statuses) - 1)
        worst = self._attempt_statuses[index]
        # Review tests steer the result through the text itself or the lead.
        if "FAILME" in request.draft.body:
            worst = contracts.CheckStatus.FAILED
        elif "WARNME" in request.draft.body:
            worst = contracts.CheckStatus.WARNING
        outcomes = [
            contracts.CheckOutcome(check, contracts.CheckStatus.PASSED, "")
            for check in contracts.ValidatorCheck
        ]
        outcomes[0] = contracts.CheckOutcome(
            contracts.ValidatorCheck.REQUIRED_SECTIONS,
            worst,
            "" if worst is contracts.CheckStatus.PASSED else "synthetic check message",
        )
        outcomes = [
            contracts.CheckOutcome(o.check, contracts.CheckStatus.FAILED, "synthetic failure")
            if o.check in self.failing_checks
            else o
            for o in outcomes
        ]
        if request.person_id in self.ineligible_person_ids:
            outcomes[-1] = contracts.CheckOutcome(
                contracts.ValidatorCheck.OPT_OUT_AND_ELIGIBILITY,
                contracts.CheckStatus.FAILED,
                "synthetic: the lead is no longer eligible",
            )
        return outcomes
