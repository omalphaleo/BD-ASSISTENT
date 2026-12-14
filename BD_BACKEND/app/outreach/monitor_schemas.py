"""Request and response shapes of the campaign execution monitor endpoints.

Needed so monitor.py, control_api.py and the generated frontend client share one contract. The
server decides which buttons are allowed (`MonitorActions`) so the browser holds no business
rules. Pydantic v2 only.
"""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.campaigns.review_schemas import (
    MAX_SECTION_CHARS,
    MAX_SECTIONS_PER_EDIT,
    EmailDetail,
    SectionName,
)
from app.outreach.pause_schemas import Note

MAX_SUBJECT_LENGTH = 255  # matches email_drafts.subject
MAX_BODY_LENGTH = 20_000


class MonitorCounts(BaseModel):
    """Queue totals. `queued` = planned, scheduled, sending or deferred; `held` = paused."""

    total: int
    sent: int
    queued: int
    held: int
    failed: int
    cancelled: int


class MonitorActions(BaseModel):
    """Which control buttons the viewer may use right now (decided on the server)."""

    can_pause: bool
    can_edit: bool
    can_approve: bool
    can_resume: bool


class MonitorResponse(BaseModel):
    """Header and progress of one campaign for the execution monitor."""

    campaign_id: uuid.UUID
    name: str
    status: str
    counts: MonitorCounts
    # When the next scheduled email goes out; None unless the campaign is running and one is
    # scheduled. `server_now` lets the countdown ignore a wrong browser clock.
    next_send_at: datetime | None
    # True during the 25-30 s warm-up after Start or Resume: the countdown is to the first email.
    warming_up: bool
    server_now: datetime
    send_gap_min_seconds: int
    send_gap_max_seconds: int
    actions: MonitorActions


class QueueRow(BaseModel):
    """One email in the job queue table."""

    message_id: uuid.UUID
    step: str
    recipient_name: str
    recipient_address: str
    subject: str | None
    status: str
    defer_reason: str | None
    when: datetime | None
    editable: bool


class QueueResponse(BaseModel):
    """One page of the job queue, with the total for the chosen filter."""

    total: int
    items: list[QueueRow]


class MessageDetail(BaseModel):
    """The full subject and body of one queue email, for inspect and edit."""

    message_id: uuid.UUID
    step: str
    recipient_name: str
    recipient_address: str
    status: str
    subject: str | None
    body: str | None
    editable: bool


class EditMessageRequest(BaseModel):
    """New subject and body for a held email."""

    subject: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SUBJECT_LENGTH)
    ]
    body: Annotated[str, StringConstraints(min_length=1, max_length=MAX_BODY_LENGTH)]
    change_reason: Note  # mandatory reason for the edit (T-253)


class EditMessageResponse(BaseModel):
    """Campaign status after an edit and the fields that really changed."""

    status: str
    changed_fields: list[str]


class InspectStep(BaseModel):
    """One email of the lead's sequence in the inspect editor, with its queue state."""

    step: int
    # The queue row of this step; None when the step was never queued (for example the lead was
    # skipped), in which case it is shown read-only.
    message_id: uuid.UUID | None
    status: str | None
    sent_at: datetime | None
    editable: bool
    email: EmailDetail


class InspectResponse(BaseModel):
    """The lead's whole sequence for the monitor's inspect editor (same shape as Draft Review)."""

    sequence_id: uuid.UUID
    recipient_name: str
    recipient_address: str
    company_name: str | None
    campaign_status: str
    steps: list[InspectStep]
    # "Remove lead from campaign": shown to whoever may control the campaign. `can_remove` is
    # true while every email is unsent; otherwise `remove_block_reason` says why it is disabled.
    # Both are false/None for a viewer who may not control the campaign (the button is hidden).
    can_remove: bool = False
    remove_block_reason: str | None = None


class RemoveLeadResponse(BaseModel):
    """Outcome of removing a lead from a campaign."""

    status: str
    removed_messages: int


class EditSectionsRequest(BaseModel):
    """The AI sections a rep changed in one unsent email; the server rebuilds the final text."""

    model_config = ConfigDict(extra="forbid")

    ai_sections: Annotated[
        dict[SectionName, Annotated[str, Field(max_length=MAX_SECTION_CHARS)]],
        Field(min_length=1, max_length=MAX_SECTIONS_PER_EDIT),
    ]
    change_reason: Note  # mandatory reason for the edit (T-253)


class ApproveChangesResponse(BaseModel):
    """Campaign status after the admin approved the changes."""

    status: str


class ActivityEntry(BaseModel):
    """One line of the audit and activity log."""

    at: datetime
    action: str
    actor_email: str | None
    detail: str | None


class ActivityResponse(BaseModel):
    """The campaign's activity log, newest first."""

    items: list[ActivityEntry]
