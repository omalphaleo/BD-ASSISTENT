"""Response shapes of the campaign activity timeline (GET /campaigns/{id}/activity).

Needed so the Activity tab, the OpenAPI schema and the generated client share one contract. The
first four entry fields (`at`, `action`, `actor_email`, `detail`) keep the shape of the earlier
audit-only activity log, so existing readers still work; the rest is the full timeline (T-537).
"""

import enum
from datetime import datetime

from pydantic import BaseModel, Field


class TimelineGroup(enum.StrEnum):
    """The filter tabs of the Activity tab; `all` is a filter value only, never an entry's group."""

    ALL = "all"
    SETUP = "setup"
    DRAFTING = "drafting"
    APPROVALS = "approvals"
    SENDING = "sending"
    REPLIES = "replies"


class TimelineEntry(BaseModel):
    """One human-readable history row of a campaign."""

    id: str = Field(description="Stable id: an audit row id or a derived-row key.")
    at: datetime
    group: TimelineGroup
    kind: str = Field(description="Stable machine name of the event, e.g. email_sent.")
    # T-669: approval rows name the lead and the actor. The description is left as it was so
    # the OpenAPI schema and the generated client do not change.
    title: str = Field(description="The sentence shown to the user; no personal data.")
    actor_name: str | None = Field(description="The acting user, or null for the system.")
    details: dict[str, object] = Field(
        description="Ids, counts, step names, reasons and reviewer feedback only."
    )
    backfilled: bool = Field(description="True when rebuilt from older rows, not recorded live.")
    # Compatibility fields of the earlier audit-only activity log.
    action: str = Field(description="Same as `kind`.")
    actor_email: str | None
    detail: str | None = Field(description="Same as `title`.")


class TimelineResponse(BaseModel):
    """One page of the campaign timeline, newest first."""

    items: list[TimelineEntry]
    total: int
    limit: int
    offset: int
    has_more: bool
