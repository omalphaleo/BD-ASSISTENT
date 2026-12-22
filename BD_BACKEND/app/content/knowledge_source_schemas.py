"""Request and response models for knowledge sources and proof-point candidates (T-607).

Needed so the admin API under /knowledge-sources and /knowledge-candidates has one validated
shape at the boundary and the generated TypeScript client has typed models to build the review
screen from. Responses carry ids, statuses, counts and the candidate text with its source
chunk; they never carry the stored file. Pasted text and edits are trimmed and bounded here.
T-611 adds the website start URL, the per-state page counts and the page list.
"""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.content.models import (
    AutoRejectReason,
    CandidateReviewState,
    CandidateVerdict,
    KnowledgePageState,
    KnowledgeSourceStatus,
    KnowledgeSourceType,
)

MAX_SOURCE_NAME_LENGTH = 255
MIN_CANDIDATE_CHARS = 20
MAX_CANDIDATE_CHARS = 600
MAX_BULK_IDS = 200

SourceName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SOURCE_NAME_LENGTH)
]
CandidateText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=MIN_CANDIDATE_CHARS, max_length=MAX_CANDIDATE_CHARS
    ),
]

# Readable wording of each automatic rejection, shown next to a hidden candidate.
AUTO_REASON_LABELS: dict[AutoRejectReason, str] = {
    AutoRejectReason.TOO_VAGUE: "Too vague",
    AutoRejectReason.NOT_USEFUL: "Not useful in a sales email",
    AutoRejectReason.NOT_IN_SOURCE: "Not in source",
    AutoRejectReason.DUPLICATE: "Duplicate",
    AutoRejectReason.NOT_JUDGED: "The AI did not judge it",
}


class SourceTextCreate(BaseModel):
    """Pasted text to add as a source (the file route takes multipart instead)."""

    model_config = ConfigDict(extra="forbid")

    name: SourceName
    # Bounded by KNOWLEDGE_TEXT_MAX_CHARS in the service; only non-empty is checked here.
    text: Annotated[str, StringConstraints(min_length=1)]


class SourceWebsiteCreate(BaseModel):
    """A website start URL to import (T-611). Allow-list and address rules are the service's."""

    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class SourceRetireRequest(BaseModel):
    """How to retire a source: whether items already approved from it are retired as well."""

    model_config = ConfigDict(extra="forbid")

    retire_approved_items: bool = False


class CandidateCounts(BaseModel):
    """How many candidates of a source are in each state (counted, never stored)."""

    pending_review: int = Field(description="Survived the filters, waiting for the admin.")
    auto_rejected: int = Field(description="Hidden by the filters; the admin can rescue them.")
    approved: int
    rejected: int


class PageCounts(BaseModel):
    """How many pages of a website source are in each state (counted from its pages table)."""

    ok: int = Field(description="Fetched and read.")
    skipped: int = Field(description="Deliberately not read (robots.txt, not HTML, too large ...).")
    failed: int = Field(description="Could not be fetched.")
    vanished: int = Field(description="Read before and gone in a later crawl.")
    waiting_analysis: int = Field(description="Read, but not yet through the AI steps.")


class SourceResponse(BaseModel):
    """One knowledge source with its pipeline status and candidate counts."""

    id: uuid.UUID
    source_type: KnowledgeSourceType
    name: str
    size_bytes: int
    status: KnowledgeSourceStatus
    error_message: str | None
    note: str | None
    chunk_count: int
    counts: CandidateCounts
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    retired_at: datetime | None
    # Website sources only (T-611); None for documents and pasted text.
    start_url: str | None = None
    page_counts: PageCounts | None = None


class PageResponse(BaseModel):
    """One page of a website source and what the last crawl did with it (never page text)."""

    id: uuid.UUID
    url: str
    state: KnowledgePageState
    reason: str | None
    http_status: int | None
    last_fetched_at: datetime | None


class PageListResponse(BaseModel):
    """A page of a website source's pages, ordered by URL."""

    items: list[PageResponse]
    total: int


class SourceUploadResponse(BaseModel):
    """Result of adding a source: the source, and whether it already existed (same content)."""

    source: SourceResponse
    already_existed: bool


class SourceListResponse(BaseModel):
    """Sources, newest first."""

    items: list[SourceResponse]
    total: int


class SourceRetireResponse(BaseModel):
    """The retired source and what retiring it changed."""

    source: SourceResponse
    candidates_retired: int
    items_retired: int


class SourceDeleteResponse(BaseModel):
    """What permanently deleting a source removed or changed (counts only, T-616)."""

    chunks_deleted: int
    candidates_deleted: int
    pages_deleted: int
    items_deleted: int
    items_retired: int


class CandidateResponse(BaseModel):
    """One proof-point candidate with the source text it was written from."""

    id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    chunk_id: uuid.UUID
    text: str
    verdict: CandidateVerdict
    auto_reason: AutoRejectReason | None
    auto_reason_label: str | None
    review_state: CandidateReviewState
    knowledge_item_id: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime
    # The chunk the candidate came from, shown next to it (already redacted).
    source_text: str
    source_location: str | None


class CandidateListResponse(BaseModel):
    """Candidates matching the filter, in the order they appeared in their source."""

    items: list[CandidateResponse]
    total: int


class CandidateApproveRequest(BaseModel):
    """Approve a candidate; `text` replaces its wording first (edit, then approve)."""

    model_config = ConfigDict(extra="forbid")

    text: CandidateText | None = None


class CandidateBulkRequest(BaseModel):
    """Candidate ids for a bulk approve or reject."""

    model_config = ConfigDict(extra="forbid")

    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_BULK_IDS)]


class CandidateBulkResponse(BaseModel):
    """A bulk result: how many changed, how many were skipped (missing or in another state)."""

    succeeded: int
    skipped: int
    knowledge_item_ids: list[uuid.UUID]
