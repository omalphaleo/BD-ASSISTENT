"""Request and response shapes of the /notifications endpoints (M5-A10).

Needed so the dashboard and bell routes, the generated frontend client and the services agree
on one contract. Pydantic v2 models only; no rules live here. Shapes hold counts, ids and the
alert title, never a recipient address, email text or lead detail.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.mail.models import ReplyCategory
from app.notifications.models import NotificationType


class DashboardScope(StrEnum):
    """Whose campaigns the figures cover: a rep's own, or every campaign (D-023, D-102)."""

    OWN = "own"
    TEAM = "team"


class ReplyCount(BaseModel):
    """How many replies carry one category (zero until M6 stores classifications, D-102)."""

    category: ReplyCategory
    count: int


class DashboardResponse(BaseModel):
    """The simple activity page of D-102: one set of figures for the caller's scope."""

    scope: DashboardScope
    as_of: datetime
    # Emails sent today (default-zone calendar day) and in the last 7 calendar days, today included.
    sent_today: int
    sent_last_7_days: int
    # Queue rows that are `failed` right now (live count, not tied to a period).
    failed_sends: int
    # Sequences in `ready` or `needs_attention`, and the part that needs a one-by-one look.
    leads_awaiting_review: int
    leads_needing_attention: int
    # Follow-ups whose planned day has passed while the first email was already sent.
    follow_ups_past_due: int
    replies: list[ReplyCount]
    replies_awaiting_handling: int
    unclear_replies: int
    missed_reply_follow_ups: int


class NotificationItem(BaseModel):
    """One in-app alert as the bell shows it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: NotificationType
    title: str
    link: str | None
    created_at: datetime
    read_at: datetime | None


class NotificationListResponse(BaseModel):
    """The newest alerts of the signed-in user plus the total number still unread."""

    items: list[NotificationItem]
    unread_count: int


class MarkAllReadResponse(BaseModel):
    """How many unread alerts the "mark all as read" call changed."""

    updated: int


class NotificationProblemResponse(BaseModel):
    """Error body of the notification routes (fixed text, no internal detail)."""

    detail: str
    code: str


class ReplySettingsVersions(BaseModel):
    """The settings-row version loaded by the admin form for each reply setting."""

    confidence_threshold: int
    sla_business_hours_end: int
    sla_reminder_interval_minutes: int


class ReplySettingsUpdate(BaseModel):
    """The complete versioned reply-settings form submission."""

    confidence_threshold: float
    sla_business_hours_end: str
    sla_reminder_interval_minutes: int
    versions: ReplySettingsVersions
    confirm_warnings: bool = False


class ReplySettingsResponse(BaseModel):
    """Effective reply settings, versions, timezone context, and server-owned bounds."""

    confidence_threshold: float
    sla_business_hours_end: str
    sla_reminder_interval_minutes: int
    sla_timezone: str
    versions: ReplySettingsVersions
    bounds: dict[str, dict[str, float | int | str]]
