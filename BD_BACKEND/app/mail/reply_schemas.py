"""Request and response shapes of the /replies endpoints (M6-A7).

Needed so the reply routes, the generated frontend client and the services agree on one contract.
Pydantic v2 models only. Every text field is plain text: the screens show it escaped and no email
HTML crosses this API (M6-A7 decision 6). `category` values are the `ReplyCategory` values.
"""

import uuid
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, Field

from app.mail.models import HANDLED_NOTE_MAX_LENGTH, HandledVia, ReplyCategory

# Longest simulated reply body accepted (M6-A7 approved addition); a real reply is far shorter.
MAX_SIMULATED_BODY_LENGTH: Final = 10_000
MAX_SIMULATED_SUBJECT_LENGTH: Final = 255


class ReplyListItem(BaseModel):
    """One classified reply as the Replies list shows it."""

    reply_id: uuid.UUID = Field(description="The stored inbound message id.")
    campaign_id: uuid.UUID
    campaign_name: str
    lead_name: str
    from_address: str
    subject: str
    category: ReplyCategory
    method: str = Field(description="rule, ai or manual; none when not classified yet.")
    confidence: float | None = Field(description="0 to 1; empty for rule and manual results.")
    received_at: datetime
    handled_at: datetime | None
    needs_attention: bool = Field(description="Unclear or unclassified: the rep must label it.")
    is_simulated: bool
    auto_opted_out: bool = Field(
        description="Unsubscribe found by the fixed rule and handled by the app: no action needed."
    )


class ReplyListResponse(BaseModel):
    """One page of replies and the total number of matching rows."""

    items: list[ReplyListItem]
    total: int
    limit: int
    offset: int


class ThreadEntry(BaseModel):
    """One email of the conversation, ours or the prospect's, as plain text."""

    direction: Literal["outbound", "inbound"]
    subject: str
    text_body: str = Field(description="Plain text: show it escaped, never as HTML.")
    occurred_at: datetime = Field(description="Sent time (ours) or received time (theirs).")
    is_selected: bool = Field(description="True for the reply this detail was opened for.")


class ReplyDetail(ReplyListItem):
    """A reply with the whole conversation, oldest first."""

    can_act: bool = Field(
        description="The caller may mark it handled or relabel it (campaign owner or lead owner)."
    )
    thread: list[ThreadEntry]
    ai_result: ReplyCategory | None = Field(
        description="What 'Handle by AI' would accept; empty when that choice is not possible."
    )
    ai_unavailable_reason: str | None = Field(description="Why 'Handle by AI' is not possible.")
    lead_opted_out: bool = Field(description="The lead or the sender has an active opt-out.")
    handled_via: HandledVia | None = Field(description="Empty if not handled, or handled earlier.")
    handled_by_name: str | None
    handled_note: str | None = Field(description="Plain text: show it escaped, never as HTML.")


class HandleRequest(BaseModel):
    """The rep's choice when marking a reply handled."""

    via: HandledVia
    category: ReplyCategory | None = Field(
        default=None, description="Manual only: the chosen result (not unclear or unclassified)."
    )
    note: str | None = Field(
        default=None,
        max_length=HANDLED_NOTE_MAX_LENGTH,
        description="Manual only: optional note, required text for 'other'.",
    )


class LabelRequest(BaseModel):
    """The category a rep picks for an unclear or unclassified reply."""

    category: ReplyCategory = Field(
        description="One of the six real categories; the other three are refused (422)."
    )


class SimulateRequest(BaseModel):
    """A fake reply to one sent email, for the mock environment (admin only)."""

    message_id: uuid.UUID = Field(description="The Outbox queue row (as in /outbox) to answer.")
    body: str = Field(min_length=1, max_length=MAX_SIMULATED_BODY_LENGTH)
    subject: str | None = Field(default=None, max_length=MAX_SIMULATED_SUBJECT_LENGTH)


class SimulateAccepted(BaseModel):
    """The stored fake reply; triage runs in the worker, so its result appears shortly."""

    reply_id: uuid.UUID = Field(description="The inbound message id; open it in /replies/{id}.")
    triage_queued: bool = Field(description="False when a triage job for it was already waiting.")


class ReplyProblemResponse(BaseModel):
    """Body of a 404, 409 or 422 answer; `code` tells the screen which case it is."""

    detail: str
    code: str
