"""Request and response shapes of the /replies endpoints (M6-A7).

Needed so the reply routes, the generated frontend client and the services agree on one contract.
Pydantic v2 models only. Every text field is plain text: the screens show it escaped and no email
HTML crosses this API (M6-A7 decision 6). `category` values are the eight `ReplyCategory` values.
"""

import uuid
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, Field

from app.mail.models import ReplyCategory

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
    method: str = Field(description="rule, ai or manual.")
    confidence: float | None = Field(description="0 to 1; empty for rule and manual results.")
    received_at: datetime
    handled_at: datetime | None
    needs_attention: bool = Field(description="Unclear or unclassified: the rep must label it.")
    is_simulated: bool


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


class LabelRequest(BaseModel):
    """The category a rep picks for an unclear or unclassified reply."""

    category: ReplyCategory = Field(
        description="One of the six real categories; unclear and unclassified are refused (422)."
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
