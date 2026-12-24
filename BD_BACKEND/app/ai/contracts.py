"""The seam between the content-and-AI engine (W1) and the campaigns workstream (W2).

Needed so the two M4 developers build in parallel against one frozen set of names and types:
W2's draft job asks a DraftingEngine for sequences, rendered edits and validation outcomes and
stores what it gets back, while W1 implements the engine in ai/engine.py. Only types, constants
and one Protocol live here, no logic. LeadFacts has no email, phone or LinkedIn field, so the
AI privacy rule (plan section 9) is structural. After M4-0 this file changes only through a pull
request both developers approve (m4.md sections 17 and 18).
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from sqlalchemy.orm import Session

from app.compliance.contracts import EligibilityReason

# Hard cap on the knowledge items one draft receives in total: proof plus offering (T-618,
# was five in m4.md section 3.1). The per-role counts are settings, never above this cap.
MAX_KNOWLEDGE_ITEMS = 3
# Every lead gets the first email plus two follow-ups, drafted together (D-082, D-090).
SEQUENCE_LENGTH = 3

# Rows in the `settings` table that W1 seeds and both lanes read (m4.md section 18.4).
SETTING_DRAFT_MODEL = "ai.draft_model"
SETTING_EMBEDDING_MODEL = "ai.embedding_model"
SETTING_DRAFT_MAX_CONCURRENCY = "ai.draft_max_concurrency"


class ValidatorCheck(StrEnum):
    """The nine automatic checks (Q-CONTENT-09), by the same values as campaigns.models.

    A mirror, not an import: `ai` sits below `campaigns` in the dependency direction, so it may
    not import the campaigns enum. tests/test_m4_seam_imports.py fails if the two ever differ.
    """

    REQUIRED_SECTIONS = "required_sections"
    LENGTH_LIMITS = "length_limits"
    NO_PLACEHOLDERS = "no_placeholders"
    LEAD_IDENTITY = "lead_identity"
    SUPPORTED_CLAIMS = "supported_claims"
    OFFERINGS_AND_BANNED_PHRASES = "offerings_and_banned_phrases"
    NO_LINKS_OR_ATTACHMENTS = "no_links_or_attachments"
    FORMATTING = "formatting"
    OPT_OUT_AND_ELIGIBILITY = "opt_out_and_eligibility"


class CheckStatus(StrEnum):
    """Result of one check, by the same values as campaigns.models.CheckStatus (a mirror)."""

    PASSED = "passed"
    WARNING = "warning"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class LeadFacts:
    """The only lead data the AI may see: first name, role and company-level facts.

    There is deliberately no email, phone or LinkedIn field, so no caller can pass one.

    Attributes:
        first_name: The person's first name, used for the fixed greeting.
        job_title: Job title as stored, if known.
        seniority: Seniority level, if known.
        department: Department, if known.
        location: City, state and country as one readable text, if known.
        company_name: Company name (possibly derived from the email domain, D-071).
        industry: Standardized industry, or None when unknown.
        employee_count: Company size, used to pick the size profile.
        technologies: Technologies the company uses.
        funding_stage: Latest funding round type, if known (D-089).
    """

    first_name: str
    job_title: str | None = None
    seniority: str | None = None
    department: str | None = None
    location: str | None = None
    company_name: str | None = None
    industry: str | None = None
    employee_count: int | None = None
    technologies: tuple[str, ...] = ()
    funding_stage: str | None = None


@dataclass(frozen=True, slots=True)
class RepSignature:
    """The sending rep's details that fixed sections (signature) need; not sent to the AI.

    The four company_* fields come from the company details setting (T-523); None or empty
    means the signature line that uses them is dropped.
    """

    name: str
    title: str | None
    company_line: str
    phone: str | None
    company_website: str | None = None
    company_linkedin: str | None = None
    company_location: str | None = None
    company_tagline: str | None = None


@dataclass(frozen=True, slots=True)
class DraftRequest:
    """Everything the engine needs to draft one lead's three-email sequence.

    Attributes:
        lead: The lead's facts.
        rep: The rep whose signature fills the fixed sections.
        feedback: Optional rep guidance when a sequence is regenerated.
    """

    lead: LeadFacts
    rep: RepSignature
    feedback: str | None = None


@dataclass(frozen=True, slots=True)
class DraftedEmail:
    """One email of a sequence: the AI-written sections plus the final rendered text.

    Attributes:
        step: 1 for the first email, 2 and 3 for the follow-ups.
        subject: Subject line (follow-ups reuse the thread).
        ai_sections: The AI-written sections by section key; the only part a rep may edit.
        body: The full text with fixed sections filled in by the composer, never by W2.
    """

    step: int
    subject: str
    ai_sections: Mapping[str, str]
    body: str


@dataclass(frozen=True, slots=True)
class GuidanceSummary:
    """Which writing guidance applied to a lead, shown on the review screen (D-113)."""

    voice_tone: str | None
    size_profile: str | None
    industry_profile: str | None


@dataclass(frozen=True, slots=True)
class DraftedSequence:
    """The engine's answer for one lead: three emails, sources used and guidance applied.

    Attributes:
        emails: The first email and the two follow-ups, in step order.
        knowledge_item_ids: Approved knowledge items SUPPLIED to the draft (at most three; empty
            when nothing fitted the lead).
        guidance: The voice and profile guidance that was applied.
        used_knowledge_item_ids: The supplied items the model reports it actually used (T-618);
            always a subset of `knowledge_item_ids`, empty when none was used.
    """

    emails: tuple[DraftedEmail, ...]
    knowledge_item_ids: tuple[uuid.UUID, ...]
    guidance: GuidanceSummary
    used_knowledge_item_ids: tuple[uuid.UUID, ...] = ()
    # Set only when the engine checks and retries its own drafts (local model, T-697).
    draft_attempts: int = 0
    draft_seconds: float = 0.0
    violation_codes: tuple[str, ...] = ()
    # (step, message) of each statement still unsupported; the lead then needs a person's review.
    review_flags: tuple[tuple[int, str], ...] = ()


class SpanField(StrEnum):
    """Which text of the email a CheckSpan points into."""

    SUBJECT = "subject"
    BODY = "body"


@dataclass(frozen=True, slots=True)
class CheckSpan:
    """The exact text one check flagged, so the review screen can highlight it (T-343).

    Attributes:
        field: The text the offsets refer to: the email subject or the full rendered body.
        start: Character offset of the first flagged character in that text.
        end: Character offset just after the last flagged character (start + len(matched_text)).
        matched_text: The flagged substring, for example "{fjkanda}". The editor, whose text is
            split into sections, finds the span again by this text, so it is the verbatim text.
        blocking: True for a hard block (the finding fails the check), False for a warning.
    """

    field: SpanField
    start: int
    end: int
    matched_text: str
    blocking: bool


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """The result of one automatic check on one email, stored by W2 as a ValidationResult.

    `spans` locates each finding in the text when it can be pinned to a substring; findings
    about the email as a whole (word count, missing fixed text, eligibility) have no span.
    """

    check: ValidatorCheck
    status: CheckStatus
    message: str
    spans: tuple[CheckSpan, ...] = ()


@dataclass(frozen=True, slots=True)
class ValidationRequest:
    """What a validation run needs: the email, who it is for and which sources are allowed.

    Attributes:
        draft: The email to check.
        lead: The lead the email is for (checks 4 and 5 compare against it).
        allowed_knowledge_item_ids: Approved items the email may draw claims from (check 5).
        person_id: The lead's person ID, for the eligibility re-check (check 9).
        attachment_names: Names of the campaign files this email will carry (the first email
            only). When present, check 7 accepts attachment wording and lists the names (T-218).
        ignored_eligibility_reasons: Eligibility reasons check 9 leaves out. Used when an email
            already inside a campaign is re-checked after an edit: the campaign's own contact
            must not trip cooling-off (D-082, T-336).
    """

    draft: DraftedEmail
    lead: LeadFacts
    allowed_knowledge_item_ids: tuple[uuid.UUID, ...]
    person_id: uuid.UUID
    attachment_names: tuple[str, ...] = ()
    ignored_eligibility_reasons: frozenset[EligibilityReason] = frozenset()


@dataclass(frozen=True, slots=True)
class EmailAssistTurn:
    """One prior turn in a single email's AI editing chat."""

    role: str
    content: str


@dataclass(frozen=True, slots=True)
class EmailAssistRequest:
    """What the engine needs to refine selected AI sections of one email."""

    step: int
    lead: LeadFacts
    instruction: str
    target_fields: tuple[str, ...]
    current_sections: Mapping[str, str]
    history: tuple[EmailAssistTurn, ...] = ()
    # Lets a local model think before answering: slower, asked for per request only.
    complex_reply: bool = False


@dataclass(frozen=True, slots=True)
class EmailAssistResult:
    """Suggested edits for the requested target fields of one email, plus a short reply."""

    reply: str
    suggested_sections: dict[str, str]


class DraftingEngine(Protocol):
    """What W2 calls; W1's ai/engine.py implements it. Each method takes a Session first.

    Raises (by the implementation, not the Protocol): AiUnavailableError when the provider is
    down and AiInvalidOutputError when its answer is unusable, both from app.ai.adapter.
    """

    def draft_sequence(self, session: Session, request: DraftRequest) -> DraftedSequence:
        """Draft the lead's three emails; nothing is written to campaign tables."""
        ...

    def render_email(
        self,
        session: Session,
        step: int,
        ai_sections: Mapping[str, str],
        lead: LeadFacts,
        rep: RepSignature,
    ) -> DraftedEmail:
        """Rebuild one email from edited AI sections so the composer always builds final text."""
        ...

    def validate_email(self, session: Session, request: ValidationRequest) -> list[CheckOutcome]:
        """Run the nine checks and return one outcome per check."""
        ...

    def assist_email(self, session: Session, request: EmailAssistRequest) -> EmailAssistResult:
        """Suggest edits to selected AI sections of one email from a rep's instruction."""
        ...
