"""Request and response shapes of the campaign creation endpoints (M4-B1).

Needed so the campaigns API, the generated frontend client and the wizard agree on one contract
before any logic exists. Pydantic v2 models only; the rules live in campaigns.services. A
campaign starts from a saved segment or from live search filters, never from raw SQL or a list
of ids the client could invent.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.campaigns.models import CampaignStatus, EligibilityResult, SequenceStatus
from app.compliance.contracts import EligibilityReason
from app.leads.filters import FilterSet

MAX_CAMPAIGN_NAME_LENGTH = 255  # matches the campaigns.name column

# Trimmed and non-empty: a blank name is rejected rather than saved as an unreadable row.
CampaignName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CAMPAIGN_NAME_LENGTH),
]


class CampaignCreate(BaseModel):
    """A new campaign: a name, where the leads come from and an optional target date.

    Give exactly one of `segment_id` (a saved segment the caller can see) or `filters` (the
    search the rep has on screen; every match is selected, "select all matching").
    """

    model_config = ConfigDict(extra="forbid")

    name: CampaignName
    segment_id: uuid.UUID | None = None
    filters: FilterSet | None = None
    # The rep's wanted end date; stored only, the estimate is M5 (D-083).
    target_completion_date: date | None = None

    @model_validator(mode="after")
    def _require_one_lead_source(self) -> Self:
        """Reject a request that names no lead source or names both.

        Raises:
            ValueError: `segment_id` and `filters` are both set or both missing.
        """
        if (self.segment_id is None) == (self.filters is None):
            raise ValueError("give exactly one of segment_id or filters")
        return self


class CampaignOwner(BaseModel):
    """The rep who owns the campaign; the sign-in email is the only display name stored."""

    id: uuid.UUID
    email: str


class ExclusionCount(BaseModel):
    """How many selected leads one eligibility reason excluded (a lead counts once, D-065)."""

    reason: EligibilityReason
    count: int


class CampaignResponse(BaseModel):
    """One campaign with its lead counts, as the wizard and the list show it."""

    id: uuid.UUID
    name: str
    status: CampaignStatus
    owner: CampaignOwner
    # None means "the owner's own mailbox" (D-013); an admin may set another one later (D-002).
    mailbox_id: uuid.UUID | None
    # The D-082 follow-up timing captured at creation.
    sequence_config: dict[str, int]
    target_completion_date: date | None
    lead_count: int
    eligible_count: int
    excluded_count: int
    # Excluded leads grouped by their first blocking reason, in EligibilityReason order.
    exclusions: list[ExclusionCount] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class CampaignListResponse(BaseModel):
    """Every campaign the caller may see, newest first."""

    items: list[CampaignResponse]


class CampaignLeadResponse(BaseModel):
    """One selected lead of a campaign with its eligibility and drafting progress.

    Deliberately holds no email, phone or LinkedIn value.
    """

    person_id: uuid.UUID
    name: str
    title: str | None
    company_name: str | None
    eligibility_result: EligibilityResult
    # Why an excluded lead is excluded; None for an eligible lead.
    exclusion_reason: EligibilityReason | None
    # None for an excluded lead and for a draft campaign (no sequence exists yet).
    sequence_id: uuid.UUID | None
    sequence_status: SequenceStatus | None


class CampaignLeadListResponse(BaseModel):
    """One page of a campaign's leads and the total number of leads."""

    items: list[CampaignLeadResponse]
    total: int
    limit: int
    offset: int
