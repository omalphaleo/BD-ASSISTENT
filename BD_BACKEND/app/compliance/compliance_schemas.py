"""Request and response models for the /opt-outs API (Pydantic v2, M3-B1).

Needed so the opt-out endpoints have a fixed, documented shape in openapi.json and the
generated frontend client used by the Opt-outs page. Free-text fields are length-limited here;
blank-after-trimming checks live in the service.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.compliance.models import OptOut, OptOutSource

MAX_REASON_LENGTH = 2000


class OptOutResponse(BaseModel):
    """One opt-out row; `is_active` is false once it has been removed."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    source: OptOutSource
    reason: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    removed_at: datetime | None
    removed_by: uuid.UUID | None
    removal_reason: str | None
    is_active: bool

    @classmethod
    def from_row(cls, row: OptOut) -> "OptOutResponse":
        """Build the response from a database row."""
        return cls(
            id=row.id,
            email=row.email_normalized,
            source=row.source,
            reason=row.reason,
            created_by=row.created_by,
            created_at=row.created_at,
            removed_at=row.removed_at,
            removed_by=row.removed_by,
            removal_reason=row.removal_reason,
            is_active=row.removed_at is None,
        )


class OptOutListResponse(BaseModel):
    """One page of opt-outs."""

    items: list[OptOutResponse]
    total: int
    limit: int
    offset: int


class AddOptOutRequest(BaseModel):
    """Body of POST /opt-outs: the address and an optional reason."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=320)
    reason: str | None = Field(default=None, max_length=MAX_REASON_LENGTH)


class ErasePersonRequest(BaseModel):
    """Body of POST /people/{id}/erase: why the person is erased (do not name the person)."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=MAX_REASON_LENGTH)


class ErasureResponse(BaseModel):
    """What an erase removed: counts per table only, never personal data."""

    id: uuid.UUID
    former_person_id: uuid.UUID
    erased_at: datetime
    removed_counts: dict[str, int]
    opt_outs_added: int


class RemoveOptOutRequest(BaseModel):
    """Body of POST /opt-outs/{id}/remove: why the address may be contacted again."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=MAX_REASON_LENGTH)
