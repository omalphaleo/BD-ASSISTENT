"""Request and response shapes of the pause-governance endpoints (T-253).

Needed so pause_governance.py, control_api.py and the generated frontend client share one
contract for the mandatory notes and the admin review. A note is trimmed and must not be empty
(blank notes are the main way a reason requirement gets bypassed). Pydantic v2 only.
"""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

MAX_NOTE_LENGTH = 2000  # one limit for every free-text note of this flow

# A trimmed, non-empty note; the 422 for a blank one comes from FastAPI before any service runs.
Note = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NOTE_LENGTH)
]


class PauseRequest(BaseModel):
    """Why the campaign is being paused (mandatory)."""

    model_config = ConfigDict(extra="forbid")

    pause_reason: Note


class RemoveLeadRequest(BaseModel):
    """Why the lead is being taken out of the campaign (mandatory)."""

    model_config = ConfigDict(extra="forbid")

    change_reason: Note


class SubmitChangesRequest(BaseModel):
    """The overall note that goes to the admin with the paused campaign's changes."""

    model_config = ConfigDict(extra="forbid")

    overall_change_note: Note


class ApproveChangesRequest(BaseModel):
    """Optional admin feedback stored with the approval."""

    model_config = ConfigDict(extra="forbid")

    admin_feedback: Note | None = None


class AdminFinalizeRequest(BaseModel):
    """Optional overall note stored with an admin's one-step approval of their own edits."""

    model_config = ConfigDict(extra="forbid")

    overall_change_note: Note | None = None


class RejectChangesRequest(BaseModel):
    """Why the admin sends the changes back (mandatory)."""

    model_config = ConfigDict(extra="forbid")

    admin_feedback: Note


class SectionDiff(BaseModel):
    """One AI section that changed: its text before the pause edits and now."""

    name: str
    before: str
    after: str


class PauseChangeItem(BaseModel):
    """One changed item: an edited email (with its section diffs) or a removed lead."""

    id: uuid.UUID
    kind: str
    lead_label: str
    step: int | None
    # The unsent queue row of an edited email, so the screen can open it in the editor; None
    # for a removal (the lead and its emails are gone).
    message_id: uuid.UUID | None
    # The address the email goes to (the lead's primary address for a removal); shown beside
    # the name so the card can be recognised and opened (T-370). None if no address is known.
    recipient_address: str | None
    sections: list[SectionDiff]
    removed_steps: list[int]
    change_reason: str
    changed_by_email: str | None
    changed_at: datetime
    # The admin's decision on this item (T-367): pending, approved or rejected.
    status: str
    admin_feedback: str | None
    reviewed_by_email: str | None
    reviewed_at: datetime | None


class UnchangedItem(BaseModel):
    """An unsent email nobody touched while paused (shown only on request)."""

    lead_label: str
    step: int


class PauseSessionView(BaseModel):
    """The header of the review: why paused, the overall note and the admin's decision."""

    id: uuid.UUID
    status: str
    pause_reason: str
    paused_by_email: str | None
    paused_at: datetime
    overall_change_note: str | None
    submitted_by_email: str | None
    submitted_at: datetime | None
    reviewed_by_email: str | None
    reviewed_at: datetime | None
    admin_feedback: str | None


class PauseReviewResponse(BaseModel):
    """Everything the admin (or the owning rep, for the feedback banner) sees for one pause.

    `session` is None when the campaign was never paused under governance (for example paused
    before this feature existed and not edited since).
    """

    campaign_status: str
    session: PauseSessionView | None
    changes: list[PauseChangeItem]
    unchanged: list[UnchangedItem]
    can_submit: bool
    can_approve: bool
    can_reject: bool
    # Admin flow (T-368): the viewer is an admin and every undecided change on this paused
    # campaign is an admin's own, so there is no rep submission to review. `admin_flow` only
    # relabels the tab; `can_admin_finalize` also needs at least one change to finalize.
    admin_flow: bool
    can_admin_finalize: bool


class PauseChangesResponse(BaseModel):
    """Campaign status after submit, approve or reject."""

    status: str
