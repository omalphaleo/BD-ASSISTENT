"""Request and response shapes of the campaign creation endpoints (M4-B1).

Needed so the campaigns API, the generated frontend client and the wizard agree on one contract
before any logic exists. Pydantic v2 models only; the rules live in campaigns.services. A
campaign starts from a saved segment or from live search filters, never from raw SQL. A list of
ticked people may narrow live filters (person_ids), but is never trusted on its own: the server
still requires every id to match the filters.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator

from app.campaigns.models import (
    CampaignStatus,
    EligibilityResult,
    SequenceStatus,
    SettingOverrideStatus,
)
from app.campaigns.selection import MAX_CAMPAIGN_LEADS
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

    Give exactly one lead source: `segment_id` (a saved segment the caller can see), `filters`
    (the search the rep has on screen; every match is selected, "select all matching") or
    `person_ids` (the leads the rep ticked on the Leads page). Ids are never trusted: the server
    looks each one up, ignores any that does not exist and runs the rest through the same
    eligibility reasons as a search, so opted-out or ineligible people are kept as excluded.
    """

    model_config = ConfigDict(extra="forbid")

    name: CampaignName
    segment_id: uuid.UUID | None = None
    filters: FilterSet | None = None
    person_ids: (
        Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_CAMPAIGN_LEADS)] | None
    ) = None
    # The rep's wanted end date; stored only, the estimate is M5 (D-083).
    target_completion_date: date | None = None
    # Optional per-campaign sending-settings override (T-358). Keys: max_per_day, max_per_hour,
    # max_people_per_company_per_day, send_window_start, send_window_end, sequence_day_gaps.
    # Missing keys take the global value; values equal to the global ones mean "use defaults".
    # A real override waits for admin approval before launch but never blocks drafting.
    custom_settings: dict[str, StrictInt | str] | None = None
    setting_override_reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _require_one_lead_source(self) -> Self:
        """Reject a request that names no lead source or names more than one.

        Raises:
            ValueError: Not exactly one of `segment_id`, `filters` and `person_ids` is set.
        """
        sources = (self.segment_id, self.filters, self.person_ids)
        if sum(source is not None for source in sources) != 1:
            raise ValueError("give exactly one of segment_id, filters or person_ids")
        return self


# Most people one "add leads" request may name (T-459); the whole campaign cap is
# MAX_CAMPAIGN_LEADS.
MAX_ADD_LEADS_PER_REQUEST = 500


class CampaignLeadsAdd(BaseModel):
    """The people to add to an existing draft campaign (T-459).

    The ids are never trusted: the server looks each one up and runs it through the same
    eligibility reasons as campaign creation. A repeated id in one request is refused (422).
    """

    model_config = ConfigDict(extra="forbid")

    person_ids: Annotated[
        list[uuid.UUID], Field(min_length=1, max_length=MAX_ADD_LEADS_PER_REQUEST)
    ]

    @model_validator(mode="after")
    def _reject_duplicates(self) -> Self:
        """Reject a request that names the same person twice.

        Raises:
            ValueError: `person_ids` holds a repeated id.
        """
        if len(set(self.person_ids)) != len(self.person_ids):
            raise ValueError("person_ids must not repeat an id")
        return self


class AddedLead(BaseModel):
    """One person attached to the campaign."""

    model_config = ConfigDict(extra="forbid")

    person_id: uuid.UUID


class SkippedLead(BaseModel):
    """One person that was not attached, and why.

    `reason` is an EligibilityReason value (opted_out, no_usable_email, replied,
    qualified_or_handed_off, possible_duplicate, cooling_off, contact_limit), or
    "already_in_campaign", or "not_found" (no such person).
    """

    model_config = ConfigDict(extra="forbid")

    person_id: uuid.UUID
    reason: str


class CampaignLeadsAddResponse(BaseModel):
    """What an "add leads" request did: who was attached and who was skipped."""

    model_config = ConfigDict(extra="forbid")

    added: list[AddedLead]
    skipped: list[SkippedLead]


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
    # The chosen mailbox's address and display name (T-245), so the list can show the sender
    # without a request per campaign. None while no mailbox is chosen.
    mailbox_email: str | None = None
    mailbox_display_name: str | None = None
    # The D-082 follow-up timing captured at creation.
    sequence_config: dict[str, int]
    target_completion_date: date | None
    lead_count: int
    eligible_count: int
    excluded_count: int
    # Excluded leads grouped by their first blocking reason, in EligibilityReason order.
    exclusions: list[ExclusionCount] = Field(default_factory=list)
    # Per-lead approval counts (T-224): how many leads wait for the admin and how many are approved.
    # The campaign status is "waiting_for_approval" while the first is above zero.
    waiting_for_approval_count: int = 0
    # Of the waiting leads, how many were requested with the whole campaign and how many one by
    # one (T-235). The two add up to waiting_for_approval_count.
    waiting_campaign_count: int = 0
    waiting_lead_count: int = 0
    approved_count: int = 0
    # Per-campaign sending-settings override (T-358): None status = global settings.
    setting_override_status: SettingOverrideStatus | None = None
    custom_settings: dict[str, object] | None = None
    setting_override_reason: str | None = None
    setting_review_note: str | None = None
    created_at: datetime
    updated_at: datetime


class ApprovalBatchResponse(BaseModel):
    """Answer of the whole-campaign request and approve-all actions (T-235)."""

    # The campaign after the action, with its new status and waiting counts.
    campaign: CampaignResponse
    # Leads that were requested (request-approval) or approved (approve-all).
    changed_count: int
    # Leads left as they were; for approve-all these went to Needs attention after the final check.
    skipped_count: int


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
    # Per-lead approval (T-224): not_requested, requested, approved or changes_requested; the
    # feedback is the admin's reason when the lead was sent back. None without a sequence.
    approval_state: str | None = None
    approval_feedback: str | None = None
    # How the open request was made (T-235): "lead" (single lead) or "campaign" (whole campaign);
    # None while no request is open. Lets each login word the lead's status correctly.
    approval_request_scope: str | None = None
    # Draft checks that ended in a warning or a failure; 0 when there is no sequence yet. Lets the
    # screen mark a Ready lead that "Approve all" will skip because it needs a human look (D-091).
    warning_count: int = 0
    failure_count: int = 0
    # Checks a reviewer ignored instead of fixing; the screen keeps such a lead flagged as needing
    # attention even though it can be approved (T-347).
    ignored_count: int = 0


class CampaignLeadListResponse(BaseModel):
    """One page of a campaign's leads and the total number of leads."""

    items: list[CampaignLeadResponse]
    total: int
    # Ready sequences in the whole campaign (not just this page); drives "Approve all ready".
    ready_count: int
    limit: int
    offset: int
