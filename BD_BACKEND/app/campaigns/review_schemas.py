"""Request and response shapes of the sequence review endpoints (M4-B4).

Needed so the review routes, the generated frontend client and the review screens (M4-B5) agree
on one contract before any logic exists. Pydantic v2 only; every rule lives in campaigns.review.
The edit request carries AI-written sections and nothing else (`extra="forbid"`), so a request
that tries to send a fixed section, a final body or any other field is refused at the boundary
(Q-CONTENT-11). No response holds an email address, phone number or LinkedIn URL.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.campaigns.models import (
    MAX_APPROVAL_NOTE_CHARS,
    CheckStatus,
    DraftValidationStatus,
    SequenceStatus,
    ValidatorCheck,
)

# Section names are short snake_case keys of the structure (for example "opening", "subject").
SectionName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
# One AI section is a few sentences; the cap keeps a request small. The word limits themselves
# are enforced by validator 2, not here.
MAX_SECTION_CHARS = 2000
MAX_FEEDBACK_CHARS = 500
MAX_REJECT_CHARS = 1000
MAX_SECTIONS_PER_EDIT = 10


class EditEmailRequest(BaseModel):
    """The AI sections a rep changed in one email; the server builds the final text itself."""

    model_config = ConfigDict(extra="forbid")

    ai_sections: Annotated[
        dict[SectionName, Annotated[str, Field(max_length=MAX_SECTION_CHARS)]],
        Field(min_length=1, max_length=MAX_SECTIONS_PER_EDIT),
    ]


class RegenerateRequest(BaseModel):
    """Optional guidance for writing the sequence again."""

    model_config = ConfigDict(extra="forbid")

    feedback: Annotated[
        str | None, StringConstraints(strip_whitespace=True, max_length=MAX_FEEDBACK_CHARS)
    ] = None


class RejectDraftsRequest(BaseModel):
    """The admin's reason for sending a campaign's drafts back to the rep (T-222)."""

    model_config = ConfigDict(extra="forbid")

    feedback: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_REJECT_CHARS)
    ]


class ApprovalRequestBody(BaseModel):
    """Optional note a rep attaches to a per-lead approval request (T-247).

    The note is trimmed; an empty or blank note is stored as no note. It is never written to the
    audit log (only the stored column and the review responses hold it).
    """

    model_config = ConfigDict(extra="forbid")

    note: Annotated[
        str | None, StringConstraints(strip_whitespace=True, max_length=MAX_APPROVAL_NOTE_CHARS)
    ] = None

    @field_validator("note")
    @classmethod
    def _blank_note_is_none(cls, value: str | None) -> str | None:
        """Turn an empty (after trimming) note into None so nothing empty is stored."""
        return value or None


class CheckSpanResponse(BaseModel):
    """The exact text one check flagged, so the screen can highlight it (T-343).

    `start` and `end` are character offsets into the email's `subject` or rendered `body`
    (`field`); `severity` is `hard_block` for a failing finding and `warning` otherwise.
    """

    field: Literal["subject", "body"]
    start: int
    end: int
    matched_text: str
    severity: Literal["hard_block", "warning"]


class CheckResultResponse(BaseModel):
    """One automatic check on one email (the nine validators, D-086)."""

    check: ValidatorCheck
    status: CheckStatus
    message: str
    # Empty for a pass and for findings about the whole email (word count, eligibility).
    spans: list[CheckSpanResponse] = []
    # True when a rep or admin dismissed this failed check (T-347); it then no longer blocks.
    ignored: bool = False
    # False for the two hard-blocking checks (1 and 9) and for a check that passed.
    can_ignore: bool = False


class IgnoreCheckRequest(BaseModel):
    """Ignore (true) or restore (false) one failed check of one email (T-347)."""

    model_config = ConfigDict(extra="forbid")

    ignored: bool


class EmailDetail(BaseModel):
    """One email of a sequence as the review screen shows it.

    `ai_sections` is the only editable part; `body` is the full text with the fixed sections
    already filled in by the composer (shown read-only).
    """

    step: int
    subject: str | None
    body: str
    ai_sections: dict[str, str]
    validation_status: DraftValidationStatus
    checks: list[CheckResultResponse]
    # True once the rep edited it, or it was regenerated (the earlier text is kept on record).
    has_history: bool


class GuidanceResponse(BaseModel):
    """Which writing guidance applied to the lead (D-113)."""

    voice_tone: str | None
    size_profile: str | None
    industry_profile: str | None


class UsedKnowledgeItem(BaseModel):
    """A knowledge item the draft used, with where it came from (T-618; shown in Stage 3b)."""

    id: uuid.UUID
    title: str
    # Name of the knowledge source the item was approved from; None for an item added by hand
    # or whose source was deleted.
    source_name: str | None = None


class SequenceSummary(BaseModel):
    """One row of the review queue."""

    id: uuid.UUID
    campaign_id: uuid.UUID
    campaign_name: str
    # The campaign owner, so the admin screen can tell an admin-owned campaign (self-approval).
    owner_id: uuid.UUID
    status: SequenceStatus
    lead_name: str
    # Person id, so the review page can link to the lead's profile.
    lead_id: uuid.UUID
    lead_title: str | None
    company_name: str | None
    warning_count: int
    failure_count: int
    updated_at: datetime
    # Per-lead approval (T-224): not_requested, requested, approved or changes_requested, the
    # same value the campaign's lead table shows, and the admin's reason when it was sent back.
    approval_state: str
    approval_feedback: str | None = None
    # The rep's note on the open request (T-247); None when there is no note or no open request.
    approval_request_note: str | None = None
    # The address the emails go to; filled on the detail view only (None in the queue list).
    lead_email: str | None = None
    # Checks a person chose to ignore instead of fixing; the lead stays flagged for attention
    # while this is above 0 (T-347).
    ignored_count: int = 0


class SequenceListResponse(BaseModel):
    """One page of the review queue and the total number of matching sequences."""

    items: list[SequenceSummary]
    total: int


class SequenceDetail(BaseModel):
    """A whole sequence for review: summary, the three emails and the applied guidance."""

    summary: SequenceSummary
    emails: list[EmailDetail]
    guidance: GuidanceResponse | None
    # The knowledge items the draft used, empty when none (T-618). Additive: old clients ignore it.
    used_knowledge_items: list[UsedKnowledgeItem] = []


class EmailChatTurn(BaseModel):
    """One prior turn in a single email's scoped AI chat."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class EmailAiAssistRequest(BaseModel):
    """Prompt and target fields for refining one email during review."""

    model_config = ConfigDict(extra="forbid")

    instruction: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_FEEDBACK_CHARS)
    ]
    target_fields: Annotated[
        list[SectionName], Field(min_length=1, max_length=MAX_SECTIONS_PER_EDIT)
    ]
    current_sections: Annotated[
        dict[SectionName, Annotated[str, Field(max_length=MAX_SECTION_CHARS)]],
        Field(default_factory=dict, max_length=MAX_SECTIONS_PER_EDIT),
    ]
    history: Annotated[list[EmailChatTurn], Field(default_factory=list, max_length=12)]
    # Lets a local model (Ollama) think before answering; much slower. Hosted models ignore it.
    complex_reply: bool = False


class EmailAiAssistResponse(BaseModel):
    """Assistant reply and suggested edits for the requested fields of one email."""

    reply: str
    suggested_sections: dict[str, str]
