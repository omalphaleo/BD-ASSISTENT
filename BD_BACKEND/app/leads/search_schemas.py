"""Request and response shapes of lead search (M3-A2).

Needed so the search endpoint, the generated frontend client and later tasks (segments,
export, NL search) agree on one contract. Pydantic v2 models only; no logic lives here.
Contact detail is limited to the primary email address: phones and the other addresses stay
on the lead page (m3.md decision 13).
"""

import enum
import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.compliance.contracts import EligibilityReason
from app.leads.filters import FilterSet, SizeBand, SortDirection, SortField
from app.leads.models import EmailVerificationStatus, LeadStatusFlagType

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
# Longest sentence NL search accepts (approved 2026-11-28); keeps the AI call small and cheap.
MAX_NL_QUERY_CHARS = 500


class Badge(enum.StrEnum):
    """Labels shown on a result row. The five approved ones (Q-LEADS-07, D-067, D-106)."""

    COOLING_OFF = "cooling_off"
    REPLIED = "replied"
    POSSIBLE_DUPLICATE = "possible_duplicate"
    UNVERIFIED_EMAIL = "unverified_email"
    OPTED_OUT = "opted_out"


class SearchRequest(BaseModel):
    """One search: the filters, the order and the page wanted."""

    model_config = ConfigDict(extra="forbid")

    filters: FilterSet = Field(default_factory=FilterSet)
    sort: SortField = SortField.NAME
    direction: SortDirection = SortDirection.ASC
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    offset: int = Field(default=0, ge=0)


class AssignedSearchRequest(SearchRequest):
    """One current-user search, with the shared contact-history status filter."""

    status: Literal["all", "done", "pending"] = "all"


class ExportRequest(BaseModel):
    """One CSV export: the filters and the order. No paging; the whole filter is exported."""

    model_config = ConfigDict(extra="forbid")

    filters: FilterSet = Field(default_factory=FilterSet)
    sort: SortField = SortField.NAME
    direction: SortDirection = SortDirection.ASC


class NlInterpretRequest(BaseModel):
    """A sentence to turn into filters, for example "CFOs at pharma companies in Karnataka"."""

    model_config = ConfigDict(extra="forbid")

    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NL_QUERY_CHARS)
    ]


class NlInterpretResponse(BaseModel):
    """The filters the AI proposed, for the user to review and edit before anything runs (M3-A6).

    `filters` already passed FilterSet validation, so it can be applied as is. Anything the app
    refused is reported rather than silently lost: `dropped_fields` names fields the AI is not
    allowed to set or gave an unusable value for; `unrecognised_terms` holds parts of the
    sentence the AI could not map, and values that are not in the data.
    """

    filters: FilterSet
    dropped_fields: list[str]
    unrecognised_terms: list[str]


class CompanySummary(BaseModel):
    """The company facts a result row shows."""

    id: uuid.UUID
    name: str
    industry: str
    employee_count: int | None
    hq_city: str | None
    hq_state: str | None
    hq_country: str | None


class OwnerSummary(BaseModel):
    """The rep who owns the lead; the user's sign-in email is the only display name stored."""

    id: uuid.UUID
    name: str


class PrimaryEmail(BaseModel):
    """The lead's primary address and whether the source verified it (D-042)."""

    address: str
    verification_status: EmailVerificationStatus


class SearchRow(BaseModel):
    """One lead in the results."""

    person_id: uuid.UUID
    first_name: str
    last_name: str | None
    title: str | None
    seniority: str | None
    city: str | None
    state: str | None
    country: str | None
    company: CompanySummary | None
    primary_email: PrimaryEmail | None
    owner: OwnerSummary | None
    last_contacted_at: datetime | None
    flags: list[LeadStatusFlagType]
    badges: list[Badge]
    # Campaign tracking (T-281): the lead's live campaign, if any, and the cooling-off window.
    active_campaign_id: uuid.UUID | None = None
    active_campaign_name: str | None = None
    active_campaign_target_date: date | None = None
    # Sequence progress in that campaign (T-248), read-only: emails sent so far, the sequence
    # length (always 3, D-084) and whether nothing more is waiting to be sent (every step was
    # sent or ended early). All three are None when there is no active campaign.
    active_campaign_steps_sent: int | None = None
    active_campaign_steps_total: int | None = None
    active_campaign_sequence_finished: bool | None = None
    in_cooling_period: bool = False
    cooling_until: datetime | None = None
    # Lead status (T-238): every eligibility reason that blocks this lead (empty = eligible), in
    # EligibilityReason order, and the Running campaign the lead is in. The campaign id and name are
    # filled only when the signed-in user may already see that campaign; in_running_campaign says
    # the lead is in one either way.
    ineligible_reasons: list[EligibilityReason] = []
    in_running_campaign: bool = False
    running_campaign_id: uuid.UUID | None = None
    running_campaign_name: str | None = None


class SearchResponse(BaseModel):
    """A page of results. `total` counts every lead matching the filters, not only this page,
    so "select all matching" can show its count without a second endpoint."""

    items: list[SearchRow]
    total: int
    limit: int
    offset: int


class AssignedSearchRow(SearchRow):
    """One lead owned by the authenticated user and its contact-history status."""

    done: bool


class AssignedSearchResponse(BaseModel):
    """A page of the authenticated user's leads, with the total after filters."""

    items: list[AssignedSearchRow]
    total: int
    limit: int
    offset: int


class FilterOptionsResponse(BaseModel):
    """The values the filter checkboxes offer, read from the data.

    Each list is capped; a name in `truncated` means that list was cut off.
    """

    industries: list[str]
    countries: list[str]
    states: list[str]
    cities: list[str]
    funding_stages: list[str]
    technologies: list[str]
    size_bands: list[SizeBand]
    flags: list[LeadStatusFlagType]
    truncated: list[str]
