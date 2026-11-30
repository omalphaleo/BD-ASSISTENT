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
    EligibilityResult,
    EmailDraft,
    EmailSequence,
    ValidationResult,
    ValidatorCheck,
)
from app.content.models import EmailStructureStep
from app.core.models import User
from app.leads.models import Person
from factories.common import next_number, persist
from factories.core import make_user
from factories.leads import make_company, make_person

# The D-082 default timing (follow-ups on business days 3 and 7) stored on every campaign.
DEFAULT_SEQUENCE_CONFIG = {"follow_up_1_business_day": 3, "follow_up_2_business_day": 7}


def make_campaign(session: Session, *, owner: User | None = None, **overrides: object) -> Campaign:
    """Insert a draft campaign owned by the given user (a new rep if none is given)."""
    fields: dict[str, object] = {
        "name": f"Campaign {next_number()}",
        "owner_id": (owner or make_user(session)).id,
        "sequence_config": dict(DEFAULT_SEQUENCE_CONFIG),
    }
    return persist(session, Campaign(**{**fields, **overrides}))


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


class RecordingSequenceQueue:
    """Stands in for the Procrastinate defer: records the sequence ids it was asked to queue."""

    def __init__(self) -> None:
        self.calls: list[list[uuid.UUID]] = []

    def __call__(self, sequence_ids: Sequence[uuid.UUID]) -> int:
        """Record the call and report every sequence as queued."""
        self.calls.append(list(sequence_ids))
        return len(sequence_ids)

    @property
    def queued(self) -> list[uuid.UUID]:
        """Every sequence id queued so far, in order."""
        return [sequence_id for call in self.calls for sequence_id in call]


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
        )

    def render_email(
        self,
        session: Session,
        step: int,
        ai_sections: Mapping[str, str],
        lead: contracts.LeadFacts,
        rep: contracts.RepSignature,
    ) -> contracts.DraftedEmail:
        """Not used by the draft job (B4's edit flow uses it)."""
        raise NotImplementedError

    def validate_email(
        self, session: Session, request: contracts.ValidationRequest
    ) -> list[contracts.CheckOutcome]:
        """Return the nine checks, all passed except the first, which has the attempt's status."""
        self.validation_requests.append(request)
        index = min(self._successful_drafts, len(self._attempt_statuses) - 1)
        worst = self._attempt_statuses[index]
        outcomes = [
            contracts.CheckOutcome(check, contracts.CheckStatus.PASSED, "")
            for check in contracts.ValidatorCheck
        ]
        outcomes[0] = contracts.CheckOutcome(
            contracts.ValidatorCheck.REQUIRED_SECTIONS,
            worst,
            "" if worst is contracts.CheckStatus.PASSED else "synthetic check message",
        )
        return outcomes
