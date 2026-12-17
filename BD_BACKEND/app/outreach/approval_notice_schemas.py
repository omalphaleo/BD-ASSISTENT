"""Response shapes of the four rep-to-admin request endpoints, with the email notice added.

Needed so the request, setting-override and submit-changes answers can say whether the admin
email was queued (`email_notification_sent`) or why it will not be sent
(`email_notification_reason`, for example "mailbox_not_connected") without adding those fields
to the shared models that the read and approve endpoints also return. The request is always
saved; the notice is informational.
"""

from pydantic import BaseModel

from app.campaigns.review_schemas import SequenceDetail
from app.campaigns.schemas import ApprovalBatchResponse
from app.outreach.pause_schemas import PauseChangesResponse
from app.outreach.schemas import SettingOverrideResponse


class ApprovalEmailNotice(BaseModel):
    """True when the admin email job was queued; False plus a reason when none will be sent."""

    # None only for a settings request that needed no approval (no email is attempted).
    email_notification_sent: bool | None = None
    email_notification_reason: str | None = None


class SequenceApprovalRequestResponse(SequenceDetail, ApprovalEmailNotice):
    """Answer of the per-lead request-approval action."""


class CampaignApprovalRequestResponse(ApprovalBatchResponse, ApprovalEmailNotice):
    """Answer of the whole-campaign request-approval action."""


class SettingOverrideRequestResponse(SettingOverrideResponse, ApprovalEmailNotice):
    """Answer of PUT settings-override (set or re-request)."""


class SubmitChangesResponse(PauseChangesResponse, ApprovalEmailNotice):
    """Answer of the paused-campaign submit-changes action."""
