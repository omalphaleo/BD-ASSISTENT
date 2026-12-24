"""The real drafting engine that campaigns code calls through the contract (M4-A4, m4.md 18.2).

Needed so W2's draft job and review screens get AI-written, composer-built, validated emails
without knowing how: AiDraftingEngine implements the DraftingEngine Protocol of app.ai.contracts.
draft_sequence() resolves the voice and size and industry guidance, retrieves the
approved knowledge items that fit the lead (at most three, possibly none; T-618), builds the
privacy-safe payload, makes one guarded structured AI call and composes the three emails;
render_email() rebuilds one email from edited AI sections through the composer, so the final
text is never assembled by W2; validate_email() runs the nine checks.
The engine only reads the database and writes nothing, so an AI outage can never leave a
half-written sequence. Only campaigns/wiring.py may import this module (integration step I1,
M4-B6).
"""

import logging
import time
import uuid
from collections.abc import Callable, Mapping

from sqlalchemy.orm import Session

from app.ai.adapter import (
    AiError,
    AiProvider,
    EmbeddingProvider,
    GenerationTask,
    build_embedding_provider,
    build_provider,
)
from app.ai.composer import compose_email
from app.ai.contracts import (
    SEQUENCE_LENGTH,
    CheckOutcome,
    DraftedEmail,
    DraftedSequence,
    DraftRequest,
    EmailAssistRequest,
    EmailAssistResult,
    GuidanceSummary,
    LeadFacts,
    RepSignature,
    ValidationRequest,
)
from app.ai.draft_retry import MAX_FEEDBACK_VIOLATIONS, best_of_attempts, draft_limits
from app.ai.draft_rules import Violation, validate_draft
from app.ai.drafting import (
    DraftedSections,
    DraftLogContext,
    draft_ai_output,
    read_draft_max_concurrency,
    read_draft_model,
    system_prompt_for,
    validate_used_knowledge,
)
from app.ai.email_assist import assist_single_email
from app.ai.lead_cleaning import clean_lead
from app.ai.payloads import build_draft_payload, redact_contact_details
from app.ai.resilience import DraftCallGuard, get_process_guard
from app.ai.retrieval import (
    REASON_EMBEDDING_FAILED,
    RetrievalQuery,
    RetrievalResult,
    retrieve_knowledge,
)
from app.ai.validators import load_structure_spec, run_validators
from app.config import Settings, get_settings
from app.content.guidance import (
    ResolvedGuidance,
    pick_industry_key,
    pick_size_key,
    resolve_profiles,
)

logger = logging.getLogger(__name__)


def retrieval_text(lead: LeadFacts, guidance: ResolvedGuidance) -> str:
    """The one text retrieval ranks by: company-level facts plus the role, no name or contact.

    Public because the knowledge_probe tool builds the very same text.

    Redacted as well, because a job title is free text from an imported spreadsheet.
    """
    parts = [lead.industry, guidance.size_profile, lead.job_title, ", ".join(lead.technologies)]
    return redact_contact_details(" | ".join(part for part in parts if part))[0]


class AiDraftingEngine:
    """Implements DraftingEngine with Gemini behind the provider-neutral adapter.

    Args:
        provider: The model provider; built from the settings (Gemini) on first use when None.
            Tests pass a FakeProvider.
        embedding_provider: Embeds the retrieval query (the local model, loaded on first use);
            built from the settings when None. Tests pass a FakeEmbeddingProvider.
        settings: Application settings; read from the environment when None.
        guard: Concurrency cap and circuit breaker; this process's shared guard when None.
        sleep: Waiting function for retries; tests pass a no-op.
    """

    def __init__(
        self,
        *,
        provider: AiProvider | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        settings: Settings | None = None,
        guard: DraftCallGuard | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._provider = provider
        self._embedding_provider = embedding_provider
        self._settings = settings
        self._guard = guard
        self._sleep = sleep

    def draft_sequence(self, session: Session, request: DraftRequest) -> DraftedSequence:
        """Draft the lead's three emails; nothing is written to the database.

        Raises:
            AiUnavailableError: no API key, the provider is down, slow or rate limited, or the
                circuit breaker is open. The sequence stays retryable.
            AiInvalidOutputError: the AI answer was unusable (bad JSON, wrong sections).
            ValidatorSetupError: an email structure was never seeded (a deployment problem).
            PayloadPrivacyError: a contact detail survived redaction; nothing was sent.
        """
        settings = self._settings or get_settings()
        # Fails first with AiUnavailableError when no key is set, before any database work.
        provider = self._provider or build_provider(settings)
        lead, rep = request.lead, request.rep

        structures = [load_structure_spec(session, step) for step in range(1, SEQUENCE_LENGTH + 1)]
        guidance = resolve_profiles(session, lead.industry, lead.employee_count)
        retrieved = self._retrieve(session, lead, guidance, settings)
        knowledge_items = [entry.item for entry in retrieved.items]
        # Numbers and short codes only: never an item's or the lead's text (T-618 decision 5).
        logger.info(
            "knowledge_supplied",
            extra={
                "knowledge_count": len(knowledge_items),
                "knowledge_roles": [entry.role.value for entry in retrieved.items],
                "knowledge_scores": [round(entry.similarity, 3) for entry in retrieved.items],
                "knowledge_reason": retrieved.reason,
            },
        )
        # Only a local provider sets model_override; it gets checked, retried drafts.
        local = bool(getattr(provider, "model_override", None))
        supplied = {str(entry.item.id): entry.role.value for entry in retrieved.items}
        guard = self._guard or get_process_guard(read_draft_max_concurrency(session))
        model = read_draft_model(session)
        # The engine sees only the first name (LeadFacts), so the log has no surname.
        log_context = DraftLogContext(
            lead_name=lead.first_name or "unknown",
            company_size="unknown" if lead.employee_count is None else str(lead.employee_count),
            industry=lead.industry or "unknown",
            tone=guidance.tone or "not set",
        )

        def draft_once(
            violations: list[Violation],
        ) -> tuple[DraftedSections, tuple[uuid.UUID, ...]]:
            # Violations go first: feedback is capped, and they matter most on a retry.
            notes = [v.message for v in violations[:MAX_FEEDBACK_VIOLATIONS]]
            if request.feedback:
                notes.append(request.feedback)
            payload = build_draft_payload(
                lead=lead,
                rep=rep,
                guidance=guidance,
                knowledge_items=knowledge_items,
                structures=structures,
                feedback="; ".join(notes) or None,
                local_model=local,
            )
            # The count says how often redaction was needed, never what was removed.
            logger.info("ai_payload_built", extra={"redaction_count": payload.redaction_count})
            output = draft_ai_output(
                provider=provider,
                settings=settings,
                guard=guard,
                model=model,
                payload_text=payload.text,
                structures=structures,
                sleep=self._sleep,
                log_context=log_context,
                task=(
                    GenerationTask.EMAIL_SEQUENCE_DRAFT
                    if local
                    else GenerationTask.EMAIL_COMPOSITION
                ),
            )
            return output, validate_used_knowledge(output, supplied)

        if local:
            sources = [f"{item.title} {item.body}" for item in knowledge_items]
            sources.append(guidance.company_description)
            checked = best_of_attempts(
                draft_once,
                lambda drafted: validate_draft(
                    drafted[0].sections,
                    clean_lead(lead),
                    limits=draft_limits(structures, lead, rep),
                    system_prompt=system_prompt_for(provider)[0],
                    sources=sources,
                ),
            )
            drafted_output, used_ids = checked.result
        else:
            drafted_output, used_ids = draft_once([])
            checked = None
        emails = tuple(
            compose_email(structure, step, sections, lead, rep)
            for step, (structure, sections) in enumerate(
                zip(structures, drafted_output.sections, strict=True), start=1
            )
        )
        return DraftedSequence(
            emails=emails,
            knowledge_item_ids=tuple(item.id for item in knowledge_items),
            guidance=GuidanceSummary(
                voice_tone=guidance.voice_tone,
                size_profile=guidance.size_profile,
                industry_profile=guidance.industry_profile,
            ),
            used_knowledge_item_ids=used_ids,
            draft_attempts=checked.attempts if checked else 0,
            draft_seconds=checked.seconds if checked else 0.0,
            violation_codes=tuple(v.code for v in checked.violations) if checked else (),
            review_flags=tuple((v.step, v.message) for v in checked.violations if v.unsupported)
            if checked
            else (),
        )

    def _retrieve(
        self,
        session: Session,
        lead: LeadFacts,
        guidance: ResolvedGuidance,
        settings: Settings,
    ) -> RetrievalResult:
        """Pick the knowledge items for the lead; any embedding trouble supplies none.

        Drafting must never fail or fall back to unrelated items because the embedding model is
        unavailable (T-618 decision 4), so building the provider is inside the same guard.
        """
        query = RetrievalQuery(
            size=pick_size_key(session, lead.employee_count),
            industry=pick_industry_key(lead.industry),
            query_text=retrieval_text(lead, guidance),
        )
        try:
            return retrieve_knowledge(
                session,
                query,
                provider=self._embedding_provider or build_embedding_provider(settings),
                settings=settings,
                sleep=self._sleep,
            )
        except AiError as error:
            logger.warning("retrieval_failed_closed error_class=%s", type(error).__name__)
            return RetrievalResult((), REASON_EMBEDDING_FAILED)

    def render_email(
        self,
        session: Session,
        step: int,
        ai_sections: Mapping[str, str],
        lead: LeadFacts,
        rep: RepSignature,
    ) -> DraftedEmail:
        """Rebuild one email from (edited) AI sections; the composer fills every fixed section.

        Raises:
            ValueError: a section name is not an AI section of this step (a crafted request).
            ValidatorSetupError: the step is unknown or its structure was never seeded.
        """
        return compose_email(load_structure_spec(session, step), step, ai_sections, lead, rep)

    def validate_email(self, session: Session, request: ValidationRequest) -> list[CheckOutcome]:
        """Run the nine checks and return one outcome per check (see ai/validators.py).

        Raises:
            ValidatorSetupError: the email's structure was never seeded.
        """
        return run_validators(session, request)

    def assist_email(self, session: Session, request: EmailAssistRequest) -> EmailAssistResult:
        """Suggest edits to selected AI sections of one email from a rep's instruction."""
        settings = self._settings or get_settings()
        provider = self._provider or build_provider(settings)
        return assist_single_email(session, request, provider=provider, settings=settings)
