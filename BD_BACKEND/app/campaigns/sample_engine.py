"""A keyless sample drafting engine for local development (M4-B6).

Needed so the whole campaign flow (create, draft, review, approve) can be tried on a developer
machine before a Gemini key exists, and so the wizard-to-review demo does not depend on a paid
service. It is only ever returned by campaigns.wiring when no key is set AND the app runs in
development; production without a key gets the real engine, which reports "AI unavailable"
(D-062: nothing written by a stand-in may ever look like real AI output). It writes plain
template text for the AI sections and then reuses the real engine for everything that must stay
real: the composer builds the final emails (so the fixed greeting, call to action and signature
are the real ones) and the nine validators check them. Every sample email says so in its text.
It uses no database table of its own and calls no network service.
"""

from collections.abc import Mapping

from sqlalchemy.orm import Session

from app.ai.contracts import (
    SEQUENCE_LENGTH,
    CheckOutcome,
    DraftedEmail,
    DraftedSequence,
    DraftingEngine,
    DraftRequest,
    EmailAssistRequest,
    EmailAssistResult,
    GuidanceSummary,
    LeadFacts,
    RepSignature,
    ValidationRequest,
)

SAMPLE_NOTE = "This is a sample draft written without an AI key."
SAMPLE_GUIDANCE = "Sample draft (no AI key)"
MAX_SUBJECT_CHARS = 60  # the subject limit of the default first-email structure (D-084)


def _sample_sections(step: int, lead: LeadFacts) -> dict[str, str]:
    """The AI-written sections of one sample email, from the lead's company-level facts only."""
    company = lead.company_name or "your company"
    role = f"as {lead.job_title}" if lead.job_title else "in your role"
    if step == 1:
        return {
            "subject": f"An idea for {company}"[:MAX_SUBJECT_CHARS],
            "opening": f"I noticed your work {role} at {company}.",
            "relevance": (
                "Alphaleo helps teams like yours get more out of their systems with practical "
                "advice and hands-on support. We work with companies across many industries and "
                "would be glad to share what has worked for others in a similar position, if "
                f"that would be useful to you. {SAMPLE_NOTE}"
            ),
        }
    if step == 2:
        return {
            "body": "Following up on my note: a short call is usually the quickest way to see "
            f"if we can help. {SAMPLE_NOTE}"
        }
    return {"close": f"Thanks, and I am happy to help whenever the timing suits you. {SAMPLE_NOTE}"}


class SampleDraftingEngine:
    """Implements DraftingEngine with template text; the real engine does composing and checks.

    Args:
        real: The real engine; its composer builds the emails and its validators check them.
    """

    def __init__(self, real: DraftingEngine) -> None:
        self._real = real

    def draft_sequence(self, session: Session, request: DraftRequest) -> DraftedSequence:
        """Return three sample emails built by the real composer; no AI call is made.

        The rep's feedback is ignored (there is no model to give it to). No knowledge items are
        cited, so a claim check can never pass because of an invented source.
        """
        emails = tuple(
            self._real.render_email(
                session, step, _sample_sections(step, request.lead), request.lead, request.rep
            )
            for step in range(1, SEQUENCE_LENGTH + 1)
        )
        return DraftedSequence(
            emails=emails,
            knowledge_item_ids=(),
            guidance=GuidanceSummary(
                voice_tone=SAMPLE_GUIDANCE, size_profile=None, industry_profile=None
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
        """Rebuild one email from edited AI sections through the real composer."""
        return self._real.render_email(session, step, ai_sections, lead, rep)

    def validate_email(self, session: Session, request: ValidationRequest) -> list[CheckOutcome]:
        """Run the nine real checks."""
        return self._real.validate_email(session, request)

    def assist_email(self, session: Session, request: EmailAssistRequest) -> EmailAssistResult:
        """Return a deterministic sample suggestion in keyless development mode."""
        suggested: dict[str, str] = {}
        for name in request.target_fields:
            current = request.current_sections.get(name, "").strip()
            if name == "subject":
                base = current or f"Quick idea for {request.lead.company_name or 'your team'}"
                suggested[name] = base[:MAX_SUBJECT_CHARS]
            else:
                note = f"({request.instruction.strip()})"
                suggested[name] = (
                    f"{current} {note}".strip() if current else f"Updated {name}. {SAMPLE_NOTE}"
                )
        return EmailAssistResult(
            reply="Sample AI preview applied (no AI key configured in development).",
            suggested_sections=suggested,
        )
