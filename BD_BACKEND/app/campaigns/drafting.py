"""Draft one lead's three-email sequence through the drafting engine and store the result (M4-B3).

Needed so each eligible lead of a submitted campaign gets its sequence drafted by W1's engine
(reached only through the contract, never imported directly), validated by the nine checks,
regenerated once when a check fails (Q-CONTENT-09) and stored with its outcome. The Procrastinate
task in tasks.py is a thin wrapper over run_draft(). The whole result is written in one
transaction, so a provider outage never leaves a half-written sequence, and a repeated job is a
no-op. W2 only stores what the engine returns: the engine decides pass, warning or fail.
T-523: the rep's signature details now include the company details setting (website, LinkedIn
page, location, tagline, default title), read when a sequence is drafted or an email is edited.
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai.adapter import (
    AiDraftAttemptsExhaustedError,
    AiInvalidOutputError,
    AiUnavailableError,
)
from app.ai.contracts import (
    CheckOutcome,
    DraftedSequence,
    DraftingEngine,
    DraftRequest,
    LeadFacts,
    RepSignature,
    ValidationRequest,
)
from app.ai.contracts import CheckStatus as EngineCheckStatus
from app.audit.services import AuditAction, record_best_effort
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
    ValidatorCheck,
)
from app.campaigns.signoff import refresh_campaign_status
from app.content.company_profile import CompanyProfile, read_company_profile
from app.content.company_rules import COMPANY_LINE
from app.content.models import EmailStructureStep
from app.core.models import User
from app.leads.models import Company, Person

logger = logging.getLogger(__name__)

# The company line of the fixed signature (Q-CONTENT-07). [ASSUMPTION] a constant until a rep
# profile exists (m4.md section 23, known gap); the real engine's composer owns the final layout.
SIGNATURE_COMPANY_LINE = COMPANY_LINE

# Step number (1 to 3) to the stored step value, in sequence order.
STEPS = (
    EmailStructureStep.FIRST_EMAIL,
    EmailStructureStep.FOLLOW_UP_1,
    EmailStructureStep.FOLLOW_UP_2,
)


@dataclass(frozen=True, slots=True)
class _Attempt:
    """One drafting try: what the engine returned and how its checks came out.

    Attributes:
        sequence: The drafted sequence, or None when the engine's output was unusable.
        outcomes: One list of check outcomes per email, in step order (empty without a sequence).
        failed: True when the output was unusable or any check failed.
    """

    sequence: DraftedSequence | None
    outcomes: tuple[list[CheckOutcome], ...]
    failed: bool
    retried: bool = False


def build_lead_facts(person: Person, company: Company | None) -> LeadFacts:
    """Collect the only lead data the AI may see (no email, phone or LinkedIn is ever read).

    Args:
        person: The lead.
        company: The lead's company, if any.
    """
    place = ", ".join(part for part in (person.city, person.state, person.country) if part)
    return LeadFacts(
        first_name=person.first_name,
        job_title=person.title,
        seniority=person.seniority,
        department=person.department,
        location=place or None,
        company_name=company.name if company else None,
        industry=company.industry if company else None,
        employee_count=company.employee_count if company else None,
        technologies=tuple(company.technologies) if company else (),
        funding_stage=company.latest_funding_round_type if company else None,
    )


def rep_display_name(owner: User) -> str:
    """The name a rep signs with: the email's local part, capitalised ("ada.lovelace@x" gives
    "Ada Lovelace"). Shared by drafting and by the send-time signature so both print the same.

    [ASSUMPTION] The name comes from the email until rep profile fields exist (m4.md section 23,
    known gap); `users.name` is not used here yet.
    """
    local_part = owner.email.split("@", 1)[0]
    name = " ".join(word.capitalize() for word in local_part.replace(".", " ").split())
    return name or owner.email


def build_rep_signature(owner: User, profile: CompanyProfile | None = None) -> RepSignature:
    """Build the signature details of the campaign owner.

    Args:
        owner: The campaign owner.
        profile: The company details (T-523). The title is the company-wide default title, since
            reps have no profile of their own; the phone stays empty. None means no company
            details (an empty website, LinkedIn, location, tagline and title).
    """
    details = profile or CompanyProfile("", "", "", "", "", "")
    return RepSignature(
        name=rep_display_name(owner),
        title=details.default_title or None,
        company_line=SIGNATURE_COMPANY_LINE,
        phone=None,
        company_website=details.website or None,
        company_linkedin=details.linkedin_url or None,
        company_location=details.location or None,
        company_tagline=details.tagline or None,
    )


def worst_status(outcomes: Sequence[CheckOutcome]) -> DraftValidationStatus:
    """Overall result of one email: failed beats warning beats passed (also used by the review)."""
    statuses = {outcome.status for outcome in outcomes}
    if EngineCheckStatus.FAILED in statuses:
        return DraftValidationStatus.FAILED
    if EngineCheckStatus.WARNING in statuses:
        return DraftValidationStatus.WARNING
    return DraftValidationStatus.PASSED


def spans_as_json(outcome: CheckOutcome) -> list[dict[str, object]]:
    """The outcome's flagged spans in the stored/API shape (`CheckSpanResponse`), T-343."""
    return [
        {
            "field": span.field.value,
            "start": span.start,
            "end": span.end,
            "matched_text": span.matched_text,
            "severity": "hard_block" if span.blocking else "warning",
        }
        for span in outcome.spans
    ]


def _attempt(
    session: Session,
    engine: DraftingEngine,
    request: DraftRequest,
    person_id: uuid.UUID,
) -> _Attempt:
    """Ask the engine for a sequence and run its checks on every email.

    Raises:
        AiUnavailableError: The provider is down; the caller must write nothing and retry later.
    """
    try:
        drafted = engine.draft_sequence(session, request)
    except AiDraftAttemptsExhaustedError:
        logger.warning("draft_invalid_output")
        return _Attempt(sequence=None, outcomes=(), failed=True, retried=True)
    except AiInvalidOutputError:
        # Logged by class only: never the output, which may echo lead data.
        logger.warning("draft_invalid_output")
        return _Attempt(sequence=None, outcomes=(), failed=True)
    outcomes = tuple(
        engine.validate_email(
            session,
            ValidationRequest(
                draft=email,
                lead=request.lead,
                allowed_knowledge_item_ids=drafted.knowledge_item_ids,
                person_id=person_id,
            ),
        )
        for email in drafted.emails
    )
    failed = any(worst_status(per_email) is DraftValidationStatus.FAILED for per_email in outcomes)
    return _Attempt(
        sequence=drafted,
        outcomes=_with_review_flags(outcomes, drafted.review_flags),
        failed=failed,
        retried=drafted.draft_attempts > 0,
    )


def _with_review_flags(
    outcomes: tuple[Sequence[CheckOutcome], ...], flags: Sequence[tuple[int, str]]
) -> tuple[Sequence[CheckOutcome], ...]:
    """Show each still-unsupported statement as a warning on the sourced-claims check (T-697)."""
    if not flags:
        return outcomes
    result = []
    for step, per_email in enumerate(outcomes, start=1):
        messages = "; ".join(message for flag_step, message in flags if flag_step == step)
        result.append(
            [
                replace(
                    outcome,
                    status=EngineCheckStatus.WARNING,
                    message=f"Needs review: {messages}",
                )
                if messages
                and outcome.check == ValidatorCheck.SUPPORTED_CLAIMS
                and outcome.status != EngineCheckStatus.FAILED
                else outcome
                for outcome in per_email
            ]
        )
    return tuple(result)


def _store(session: Session, sequence: EmailSequence, attempt: _Attempt) -> None:
    """Replace the sequence's drafts and check results with the attempt's, in the caller's
    transaction.

    Old drafts are deleted first (their results go with them by cascade), so a re-run after a
    crash rewrites cleanly instead of colliding with the unique constraints. Each step's edit
    history is carried over to its new draft, so the earlier text a rep edited or regenerated
    away stays on record (m4.md section 3.3 item 7, Q-CONTENT-11).
    """
    history_by_step = {
        draft.step: draft.edit_history
        for draft in session.scalars(
            select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)
        )
    }
    session.execute(delete(EmailDraft).where(EmailDraft.sequence_id == sequence.id))
    drafted = attempt.sequence
    if drafted is None:  # nothing usable came back twice: no drafts, the rep sees "needs attention"
        sequence.guidance = None
        sequence.knowledge_item_ids = None
        sequence.used_knowledge_item_ids = []
        return
    sequence.guidance = {
        "voice_tone": drafted.guidance.voice_tone,
        "size_profile": drafted.guidance.size_profile,
        "industry_profile": drafted.guidance.industry_profile,
    }
    sequence.knowledge_item_ids = [str(item_id) for item_id in drafted.knowledge_item_ids]
    sequence.used_knowledge_item_ids = [str(item_id) for item_id in drafted.used_knowledge_item_ids]
    for step, email, outcomes in zip(STEPS, drafted.emails, attempt.outcomes, strict=True):
        draft = EmailDraft(
            sequence_id=sequence.id,
            step=step,
            ai_sections=dict(email.ai_sections),
            subject=email.subject,
            body=email.body,
            validation_status=worst_status(outcomes),
            edit_history=history_by_step.get(step, []),
        )
        session.add(draft)
        session.flush()
        session.add_all(
            ValidationResult(
                draft_id=draft.id,
                check_id=ValidatorCheck(outcome.check.value),
                status=CheckStatus(outcome.status.value),
                message=outcome.message,
                spans=spans_as_json(outcome),
            )
            for outcome in outcomes
        )


def _check_counts(session: Session, sequence_id: uuid.UUID) -> tuple[int, int]:
    """How many checks of the sequence's drafts failed and how many gave a warning."""
    counts = dict(
        session.execute(
            select(ValidationResult.status, func.count())
            .join(EmailDraft, EmailDraft.id == ValidationResult.draft_id)
            .where(
                EmailDraft.sequence_id == sequence_id,
                ValidationResult.status.in_([CheckStatus.FAILED, CheckStatus.WARNING]),
            )
            .group_by(ValidationResult.status)
        ).all()
    )
    return counts.get(CheckStatus.FAILED, 0), counts.get(CheckStatus.WARNING, 0)


def finalize_campaign(session: Session, campaign_id: uuid.UUID) -> bool:
    """Move the campaign to awaiting_review once no sequence is still generating.

    The campaign row is locked first so two jobs finishing at the same moment cannot both read
    "one left" and skip the transition.

    Returns:
        True when the campaign was moved to awaiting_review by this call.
    """
    campaign = session.scalars(
        select(Campaign).where(Campaign.id == campaign_id).with_for_update()
    ).one()
    if campaign.status is not CampaignStatus.GENERATING:
        return False
    remaining = session.scalar(
        select(func.count())
        .select_from(EmailSequence)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(
            CampaignLead.campaign_id == campaign_id,
            EmailSequence.status == SequenceStatus.GENERATING,
        )
    )
    if remaining:
        return False
    campaign.status = CampaignStatus.AWAITING_REVIEW
    # Activity timeline (T-537): "drafting finished". Best effort, so it never blocks the move.
    record_best_effort(
        session,
        action=AuditAction.CAMPAIGN_DRAFTING_FINISHED,
        object_type="campaign",
        object_id=str(campaign.id),
    )
    # A regenerated lead may sit beside approved or waiting ones (T-224): use their status.
    refresh_campaign_status(session, campaign)
    return True


def run_draft(
    session: Session,
    sequence_id: uuid.UUID,
    engine: DraftingEngine,
    feedback: str | None = None,
) -> SequenceStatus | None:
    """Draft, check and store one sequence; safe to run again (a finished sequence is skipped).

    Steps: lock the sequence, build the facts the engine may see, draft and check, regenerate
    once if a check failed (Q-CONTENT-09), write everything in one transaction, then let the
    campaign move on when its last sequence is done. Commits on success.

    Args:
        session: Open session; committed on success, rolled back on failure.
        sequence_id: The sequence to draft.
        engine: The drafting engine (the real one via wiring, a fake in tests).
        feedback: The rep's guidance when the sequence is regenerated on request (M4-B4); both
            the first try and the automatic regeneration use it.

    Returns:
        The sequence's new status, or None when there was nothing to do (not found, no longer
        generating, or its campaign is no longer generating).

    Raises:
        AiUnavailableError: The provider is down. Nothing was written; the sequence stays
            generating so the queue's retry (or the owner's retry) can run it again.
    """
    sequence = session.scalars(
        select(EmailSequence).where(EmailSequence.id == sequence_id).with_for_update()
    ).one_or_none()
    if sequence is None or sequence.status is not SequenceStatus.GENERATING:
        return None
    lead = session.get(CampaignLead, sequence.campaign_lead_id)
    campaign = session.get(Campaign, lead.campaign_id) if lead else None
    if lead is None or campaign is None or campaign.status is not CampaignStatus.GENERATING:
        return None
    person = session.get(Person, lead.person_id)
    owner = session.get(User, campaign.owner_id)
    if person is None or owner is None:  # cannot happen: both foreign keys are enforced
        return None
    company = session.get(Company, person.company_id) if person.company_id else None
    request = DraftRequest(
        lead=build_lead_facts(person, company),
        rep=build_rep_signature(owner, read_company_profile(session)),
        feedback=feedback,
    )

    try:
        attempt = _attempt(session, engine, request, person.id)
        # An engine that already retried its own drafts is not asked again (T-697).
        if attempt.failed and not attempt.retried:
            # One automatic regeneration, with the rep's feedback if there was any.
            retry = _attempt(session, engine, request, person.id)
            # Keep the first drafts only if the retry produced nothing usable while the first did;
            # the sequence is "failed" either way, because both tries failed.
            if retry.sequence is not None or attempt.sequence is None:
                attempt = retry
    except AiUnavailableError:
        # Nothing was written yet; rolling back releases the row lock so a retry can run.
        session.rollback()
        raise

    _store(session, sequence, attempt)
    # A statement the input does not support always needs a person (never auto-approved).
    flagged = attempt.sequence is not None and bool(attempt.sequence.review_flags)
    sequence.status = (
        SequenceStatus.NEEDS_ATTENTION if attempt.failed or flagged else SequenceStatus.READY
    )
    if attempt.sequence is not None and attempt.sequence.draft_attempts:
        # Rule codes and numbers only, never draft or lead text.
        logger.info(
            "draft_quality sequence_id=%s attempts=%d seconds=%.0f violations=%s",
            sequence.id,
            attempt.sequence.draft_attempts,
            attempt.sequence.draft_seconds,
            ",".join(attempt.sequence.violation_codes) or "none",
        )
    sequence.approval_requested_at = None  # new text: any earlier request no longer applies
    sequence.approval_request_scope = None
    sequence.approval_request_note = None
    session.flush()
    # Activity timeline (T-537): one row per lead with the validation counts (ids and counts only).
    failed_checks, warning_checks = _check_counts(session, sequence.id)
    record_best_effort(
        session,
        action=AuditAction.CAMPAIGN_SEQUENCE_DRAFTED,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={
            "sequence_id": str(sequence.id),
            "person_id": str(lead.person_id),
            "status": sequence.status.value,
            "emails": len(attempt.sequence.emails) if attempt.sequence else 0,
            "failed_checks": failed_checks,
            "warning_checks": warning_checks,
        },
    )
    finalize_campaign(session, campaign.id)
    session.commit()
    logger.info(
        "sequence_drafted sequence_id=%s status=%s emails=%d",
        sequence.id,
        sequence.status.value,
        len(attempt.sequence.emails) if attempt.sequence else 0,
    )
    return sequence.status
