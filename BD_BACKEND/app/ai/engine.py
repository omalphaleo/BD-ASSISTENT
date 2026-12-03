"""The real drafting engine that campaigns code calls through the contract (M4-A4, m4.md 18.2).

Needed so W2's draft job and review screens get AI-written, composer-built, validated emails
without knowing how: AiDraftingEngine implements the DraftingEngine Protocol of app.ai.contracts.
draft_sequence() resolves the voice and size and industry guidance, retrieves at most five
approved knowledge items, builds the privacy-safe payload, makes one guarded structured AI call
and composes the three emails; render_email() rebuilds one email from edited AI sections through
the composer, so the final text is never assembled by W2; validate_email() runs the nine checks.
The engine only reads the database and writes nothing, so an AI outage can never leave a
half-written sequence. Only campaigns/wiring.py may import this module (integration step I1,
M4-B6).
"""

import logging
import time
from collections.abc import Callable, Mapping

from sqlalchemy.orm import Session

from app.ai.adapter import AiProvider, build_provider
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
from app.ai.drafting import draft_ai_sections, read_draft_max_concurrency, read_draft_model
from app.ai.email_assist import assist_single_email
from app.ai.payloads import build_draft_payload, redact_contact_details
from app.ai.resilience import DraftCallGuard, get_process_guard
from app.ai.retrieval import RetrievalQuery, retrieve_knowledge
from app.ai.validators import load_structure_spec, run_validators
from app.config import Settings, get_settings
from app.content.guidance import (
    ResolvedGuidance,
    pick_industry_key,
    pick_size_key,
    resolve_profiles,
)

logger = logging.getLogger(__name__)


def _retrieval_text(lead: LeadFacts, guidance: ResolvedGuidance) -> str:
    """The one text retrieval ranks by: company-level facts plus the role, no name or contact.

    Redacted as well, because a job title is free text from an imported spreadsheet.
    """
    parts = [lead.industry, guidance.size_profile, lead.job_title, ", ".join(lead.technologies)]
    return redact_contact_details(" | ".join(part for part in parts if part))[0]


class AiDraftingEngine:
    """Implements DraftingEngine with Gemini behind the provider-neutral adapter.

    Args:
        provider: The model provider; built from the settings (Gemini) on first use when None.
            Tests pass a FakeProvider.
        settings: Application settings; read from the environment when None.
        guard: Concurrency cap and circuit breaker; this process's shared guard when None.
        sleep: Waiting function for retries; tests pass a no-op.
    """

    def __init__(
        self,
        *,
        provider: AiProvider | None = None,
        settings: Settings | None = None,
        guard: DraftCallGuard | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._provider = provider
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
        knowledge_items = retrieve_knowledge(
            session,
            RetrievalQuery(
                size=pick_size_key(session, lead.employee_count),
                industry=pick_industry_key(lead.industry),
                query_text=_retrieval_text(lead, guidance),
            ),
            provider=provider,
            settings=settings,
            sleep=self._sleep,
        )
        payload = build_draft_payload(
            lead=lead,
            rep=rep,
            guidance=guidance,
            knowledge_items=knowledge_items,
            structures=structures,
            feedback=request.feedback,
        )
        # The count says how often redaction was needed, never what was removed.
        logger.info("ai_payload_built", extra={"redaction_count": payload.redaction_count})

        guard = self._guard or get_process_guard(read_draft_max_concurrency(session))
        sections_by_step = draft_ai_sections(
            provider=provider,
            settings=settings,
            guard=guard,
            model=read_draft_model(session),
            payload_text=payload.text,
            structures=structures,
            sleep=self._sleep,
        )
        emails = tuple(
            compose_email(structure, step, sections, lead, rep)
            for step, (structure, sections) in enumerate(
                zip(structures, sections_by_step, strict=True), start=1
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
        )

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
