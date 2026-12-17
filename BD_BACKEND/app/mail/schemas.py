"""Response shapes of the /outbox endpoints (M5-A6).

Needed so the routes, the generated frontend client (M5-A8) and the services agree on one
contract. Pydantic v2 models only. The list is the sending queue with the stored copy linked
once sent (M5-A6 decision 7); the detail carries the finished email for the sandboxed preview.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class OutboxItem(BaseModel):
    """One queue row as the Outbox list shows it."""

    message_id: uuid.UUID = Field(description="The queue row (outreach message) id.")
    campaign_id: uuid.UUID
    campaign_name: str
    step: str = Field(description="first_email, follow_up_1 or follow_up_2.")
    status: str
    recipient_address: str
    recipient_name: str
    subject: str | None = Field(description="Known once the email was sent.")
    planned_for: datetime
    scheduled_for: datetime | None
    sent_at: datetime | None
    defer_reason: str | None = Field(description="Why the message waits (machine-readable).")
    attempts: int
    next_retry_at: datetime | None
    has_copy: bool = Field(description="True once the sent email can be opened.")
    would_be_blocked_in_real_mode: bool = Field(
        description="The recipient is not on the test-recipient list (D-081); a badge only."
    )


class OutboxListResponse(BaseModel):
    """One page of the Outbox and the total number of matching rows."""

    items: list[OutboxItem]
    total: int
    limit: int
    offset: int


class OutboxDetail(OutboxItem):
    """A sent email exactly as the recipient would see it."""

    html_body: str = Field(description="Show only in a sandboxed iframe, never inject it raw.")
    text_body: str
    headers: dict[str, str]
    internet_message_id: str


class OutboxProblemResponse(BaseModel):
    """Body of a 404 or 409 answer; `code` tells the screen which case it is."""

    detail: str
    code: str


class DraftPreviewResponse(BaseModel):
    """A saved draft rendered as the recipient will receive it (T-527); nothing is stored."""

    subject: str
    html_body: str = Field(description="Show only in a sandboxed iframe, never inject it raw.")
    text_body: str
