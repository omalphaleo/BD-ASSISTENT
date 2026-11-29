"""Request and response shapes of the knowledge base endpoints (M4-A1).

Needed so the /knowledge-items endpoints, the generated frontend client (M4-A5) and the services
agree on one contract before any logic exists. Pydantic v2 models only; no logic lives here
except field validation. Tags are the size and industry profile keys, so a typo can never
create a tag that no lead will ever match.
"""

import enum
import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.content.models import (
    IndustryProfileKey,
    KnowledgeItemStatus,
    KnowledgeItemType,
    SizeProfileKey,
)

MAX_TITLE_LENGTH = 255  # matches the knowledge_items.title column
# A knowledge item is a short fact sheet, not a document: this keeps one embedding input small
# and stops a pasted file from being sent to the embedding model.
MAX_BODY_LENGTH = 8000
MAX_TAGS = 10  # more than the number of profile keys, so an item can carry every one

# Trimmed and non-empty: a blank title or body is rejected rather than saved.
ItemTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE_LENGTH)
]
ItemBody = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_BODY_LENGTH)
]


class EmbeddingStatus(enum.StrEnum):
    """Where an approved item stands on its way into retrieval.

    embedded: a vector made from the current text and the configured model exists.
    pending: no vector yet (the job is queued or running).
    stale: a vector exists but the text or the configured model changed since.
    failed: the job gave up; the item stays out of retrieval until it is edited and approved
        again.
    """

    EMBEDDED = "embedded"
    PENDING = "pending"
    STALE = "stale"
    FAILED = "failed"


class KnowledgeItemCreate(BaseModel):
    """A new knowledge item. It starts as a draft; an admin approves it separately (D-088).

    Empty tag lists mean "relevant to every size" and "relevant to every industry".
    """

    model_config = ConfigDict(extra="forbid")

    type: KnowledgeItemType
    title: ItemTitle
    body: ItemBody
    size_tags: list[SizeProfileKey] = []
    industry_tags: list[IndustryProfileKey] = []


class KnowledgeItemUpdate(BaseModel):
    """Changes to an item; at least one field must be given.

    Editing an approved item returns it to draft and it needs approving again (M4-A1 decision 1).
    """

    model_config = ConfigDict(extra="forbid")

    title: ItemTitle | None = None
    body: ItemBody | None = None
    size_tags: list[SizeProfileKey] | None = None
    industry_tags: list[IndustryProfileKey] | None = None

    @model_validator(mode="after")
    def _require_a_change(self) -> Self:
        """Reject an empty update.

        Raises:
            ValueError: no field was given.
        """
        if (
            self.title is None
            and self.body is None
            and self.size_tags is None
            and self.industry_tags is None
        ):
            raise ValueError("give at least one field to change")
        return self


class KnowledgeItemResponse(BaseModel):
    """One knowledge item as the screens show it."""

    id: uuid.UUID
    type: KnowledgeItemType
    title: str
    body: str
    status: KnowledgeItemStatus
    size_tags: list[SizeProfileKey]
    industry_tags: list[IndustryProfileKey]
    # None unless the item is approved; only approved items have an embedding story.
    embedding_status: EmbeddingStatus | None
    # Exception class name of the last failure, never a message or any item text.
    embedding_error_class: str | None
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    updated_at: datetime


class KnowledgeItemListResponse(BaseModel):
    """Every knowledge item, newest first, optionally filtered by status."""

    items: list[KnowledgeItemResponse]
    total: int
