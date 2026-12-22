"""Request and response shapes of the /sending endpoints (M5-A1).

Needed so the routes, the generated frontend client (M5-A9) and the services agree on one
contract. Pydantic v2 models only; shape checks live here (strict whole numbers, trimmed text,
named length limits). Range and cross-field rules live in settings.py so there is one source.
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints

from app.outreach.models import MailboxConnectionStatus

# Named limits (CLAUDE.md rule 8); display_name matches the mailboxes.display_name column.
MAX_DISPLAY_NAME_LENGTH = 255
MAX_ADDRESS_LENGTH = 320
MAX_TIMEZONE_NAME_LENGTH = 64  # matches people.timezone

DisplayName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DISPLAY_NAME_LENGTH)
]


class LimitValues(BaseModel):
    """Every sending limit. Strict integers: `true` or `"30"` are rejected, not coerced."""

    mailbox_daily_cap: StrictInt
    mailbox_hourly_cap: StrictInt
    person_contact_limit: StrictInt
    min_gap_business_days: StrictInt
    company_daily_cap: StrictInt
    cooling_off_days: StrictInt
    window_start: str = Field(max_length=5, description="24-hour local time, HH:MM")
    window_end: str = Field(max_length=5, description="24-hour local time, HH:MM")
    sequence_day_gaps: str = Field(
        default="0,3,7",
        max_length=16,
        description="Days after the previous step, e.g. 0,3,7 (step 3 lands on day 10).",
    )


class FieldBounds(BaseModel):
    """An inclusive whole-number range a limit must stay inside (T-361)."""

    minimum: int
    maximum: int


class LimitsResponse(BaseModel):
    """The effective limits and, per field, the row version the screen must send back."""

    values: LimitValues
    versions: dict[str, int] = Field(
        description="Version of each field's saved row; 0 means the code default is in use."
    )
    bounds: dict[str, FieldBounds] = Field(
        default_factory=dict,
        description="Allowed range per limit field, so the form shows the server's own rules.",
    )


class LimitsUpdate(BaseModel):
    """A complete limits form: all values, the versions seen, and whether warnings were accepted."""

    values: LimitValues
    versions: dict[str, StrictInt]
    confirm_conflicts: bool = False


class SendingProblemResponse(BaseModel):
    """Body of a 409 or 422 answer. `code` tells the screen which case it is."""

    detail: str
    code: str
    warnings: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    field_errors: dict[str, str] = Field(
        default_factory=dict, description="Field name -> message, for marking the bad input."
    )


class TestRecipientsResponse(BaseModel):
    """The test-recipient allow-list and its row version (0 = never saved, empty list)."""

    __test__ = False  # not a pytest class, despite the name

    addresses: list[str]
    version: int


class TestRecipientsUpdate(BaseModel):
    """The whole new list and the version the screen loaded."""

    __test__ = False

    addresses: list[Annotated[str, Field(max_length=MAX_ADDRESS_LENGTH)]]
    version: StrictInt


class DefaultTimezoneResponse(BaseModel):
    """The global default zone (IANA name) and its row version (0 = never saved, code default)."""

    name: str
    version: int


class DefaultTimezoneUpdate(BaseModel):
    """The new zone name (exact IANA spelling) and the version the screen loaded."""

    name: str = Field(max_length=MAX_TIMEZONE_NAME_LENGTH)
    version: StrictInt


class MailboxResponse(BaseModel):
    """One mailbox as the admin sees it. Never holds credentials."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    address: str
    display_name: str | None
    owner_id: uuid.UUID | None
    is_active: bool
    # Mailbox Approval Gate state (M7-B1); informational in mock mode.
    connection_status: MailboxConnectionStatus
    # The owner disconnected it (T-665): shown as history only, never activated or approved.
    is_disconnected: bool = False
    created_at: datetime
    updated_at: datetime


class MailboxListResponse(BaseModel):
    """Every mailbox, oldest first."""

    items: list[MailboxResponse]


class OwnMailboxResponse(BaseModel):
    """One of the rep's own mailboxes, as the campaign wizard's picker shows it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    address: str
    display_name: str | None
    # Lets the wizard explain why a mailbox cannot be picked yet (M7-B1).
    connection_status: MailboxConnectionStatus


class OwnMailboxListResponse(BaseModel):
    """The rep's active mailboxes, oldest first (approved only unless the caller opts in)."""

    items: list[OwnMailboxResponse]


class CampaignMailboxUpdate(BaseModel):
    """The mailbox a campaign sends from (must be one of the rep's own, active)."""

    model_config = ConfigDict(extra="forbid")

    mailbox_id: uuid.UUID


class CampaignMailboxResponse(BaseModel):
    """The campaign and the mailbox now assigned to it."""

    campaign_id: uuid.UUID
    mailbox_id: uuid.UUID


class MailboxCreate(BaseModel):
    """A new mailbox. The address is stored lowercase and is unique."""

    address: str = Field(max_length=MAX_ADDRESS_LENGTH)
    display_name: DisplayName | None = None
    owner_id: uuid.UUID | None = None
    is_active: bool = True


class MailboxUpdate(BaseModel):
    """Fields to change; fields left out stay as they are (`owner_id: null` clears the owner).

    The address cannot be changed: it is the mailbox's identity in the send history.
    """

    display_name: DisplayName | None = None
    owner_id: uuid.UUID | None = None
    is_active: bool | None = Field(default=None)


class ControlProblemResponse(BaseModel):
    """Body of a 404 or 409 answer of the campaign-operation routes (M5-A4).

    `code` tells the screen which case it is; `skipped` is filled only for `no_plannable_leads`.
    """

    detail: str
    code: str
    skipped: dict[str, int] = Field(default_factory=dict)


MAX_OVERRIDE_NOTE_LENGTH = 1000  # matches campaigns.setting_override.MAX_OVERRIDE_REASON_LENGTH


class SettingOverrideRequest(BaseModel):
    """A rep's custom sending settings for one campaign (T-358).

    Keys: max_per_day, max_per_hour, max_people_per_company_per_day, send_window_start,
    send_window_end, max_emails_per_contact_30d (3 or 4; the schedule needs that many steps),
    sequence_day_gaps ("0,3,7": days after the previous step). Missing keys take
    the current global value. Strict types: `true` or `"30"` for a number are rejected.
    """

    custom_settings: dict[str, StrictInt | str]
    reason: str | None = Field(default=None, max_length=MAX_OVERRIDE_NOTE_LENGTH)


class SettingOverrideApproveRequest(BaseModel):
    """Optional note an admin may attach when approving, and optionally corrected settings.

    `custom_settings` (same keys and strict types as `SettingOverrideRequest`) lets the admin
    approve a changed version of what the rep asked for; missing keys keep the requested value.
    """

    note: str | None = Field(default=None, max_length=MAX_OVERRIDE_NOTE_LENGTH)
    custom_settings: dict[str, StrictInt | str] | None = None


class SettingOverrideRejectRequest(BaseModel):
    """The admin's reason for rejecting; required, so the rep knows what to change."""

    note: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_OVERRIDE_NOTE_LENGTH),
    ]


class SendingDefaultsResponse(BaseModel):
    """The global settings a new campaign inherits, under the override keys (T-358)."""

    global_settings: dict[str, StrictInt | str]
    global_day_offsets: list[int] = Field(description="Days from launch per step, e.g. 0,3,10.")
    bounds: dict[str, FieldBounds] = Field(
        default_factory=dict, description="Allowed range per limit field (T-361)."
    )
    min_gap_business_days: int = Field(
        default=1, description="Global minimum days between emails; the cadence must respect it."
    )
    person_contact_limit: int = Field(
        default=3, description="Global emails per contact in 30 days; caps the cadence length."
    )


class SettingOverrideResponse(BaseModel):
    """Global settings beside a campaign's override, for the comparison card and the rep's form."""

    campaign_id: uuid.UUID
    status: str | None = Field(description="null, pending_approval, approved or rejected.")
    global_settings: dict[str, StrictInt | str]
    custom_settings: dict[str, StrictInt | str] | None
    global_day_offsets: list[int] = Field(description="Days from launch per step, e.g. 0,3,10.")
    custom_day_offsets: list[int] | None
    bounds: dict[str, FieldBounds] = Field(
        default_factory=dict, description="Allowed range per limit field (T-361)."
    )
    min_gap_business_days: int = Field(
        default=1, description="Global minimum days between emails; the cadence must respect it."
    )
    person_contact_limit: int = Field(
        default=3, description="Global emails per contact in 30 days; caps the cadence length."
    )
    reason: str | None
    reviewed_by_id: uuid.UUID | None
    reviewed_at: datetime | None
    review_note: str | None
    warnings: list[str] = Field(default_factory=list)


class StartRequest(BaseModel):
    """Optional body of Start and Resume: the 15-minute slot to begin at (null = begin now)."""

    scheduled_start_at: datetime | None = Field(
        default=None,
        description="One of the `start_at` values of GET /campaigns/available-slots (UTC).",
    )


class StartSlot(BaseModel):
    """One offered start time with its projected finish (for the Start screen)."""

    start_at: datetime = Field(description="The slot as a UTC instant; send this back to start.")
    start_local: str = Field(description="The slot as HH:MM in the response's `timezone`.")
    estimated_finish_at: datetime = Field(description="When the last first email should be sent.")
    finish_with_buffer_at: datetime = Field(description="`estimated_finish_at` plus the buffer.")


class AvailableSlotsResponse(BaseModel):
    """The start slots of one day under the live sending settings, and why there are none."""

    slots: list[StartSlot]
    timezone: str
    window_start_local: str = Field(description="Sending window start, HH:MM (from settings).")
    window_end_local: str = Field(description="Sending window end, HH:MM (from settings).")
    estimated_send_minutes: int
    buffer_minutes: int
    total_required_minutes: int
    unavailable_reason: str | None = None
    next_available_date: date = Field(
        description="The next sending day after `date` (for the screen's next-day shortcut)."
    )
    start_now_available: bool = Field(
        description="True when starting right now fits the window, the caps and the buffer."
    )
    start_now_finish_at: datetime | None = Field(
        default=None, description="When the last first email would go if started now."
    )


class StartResponse(BaseModel):
    """Result of "Start sending": leads planned, rows created and leads skipped by reason."""

    status: str
    planned_leads: int
    created_messages: int
    skipped: dict[str, int]


class PauseResponse(BaseModel):
    """Result of pausing: the new status and how many waiting messages were held."""

    status: str
    held_messages: int


class ResumeResponse(BaseModel):
    """Result of resuming: the new status and how many held messages were planned again."""

    status: str
    resumed_messages: int


class CampaignEstimateResponse(BaseModel):
    """The completion estimate. An approximation: `assumptions` must be shown beside the dates.

    Named `Campaign...` so it does not collide with the import estimate (`EstimateResponse` in
    imports/schemas.py): a clash makes the generated client rename both models.
    """

    status: str
    remaining_first_emails: int
    daily_capacity: int
    first_email_business_days: int
    estimated_first_email_end: date | None
    estimated_end_date: date | None
    target_completion_date: date | None
    target_met: bool | None
    sequence_calendar_days: int
    warnings: list[str]
    assumptions: list[str]


class StepCell(BaseModel):
    """One step of one lead's sequence as the operation panel shows it (M5-A8)."""

    status: str = Field(description="Queue status: planned, scheduled, held, sent, failed ...")
    when: datetime = Field(description="Send time if sent, else scheduled time, else planned time.")
    defer_reason: str | None = Field(description="Why the message waits (machine-readable).")


class LeadSendingRow(BaseModel):
    """One lead of a started campaign with the three step cells (a step may be absent)."""

    person_id: uuid.UUID
    name: str
    title: str | None
    company_name: str | None
    recipient_address: str
    first_email: StepCell | None
    follow_up_1: StepCell | None
    follow_up_2: StepCell | None


class SendingStatusResponse(BaseModel):
    """One page of per-lead sending status plus the campaign totals by queue status."""

    totals: dict[str, int] = Field(description="Number of queue rows per status.")
    items: list[LeadSendingRow]
    total: int = Field(description="Leads that have queued messages.")
    limit: int
    offset: int
