"""Admin sign-off state of a campaign's drafts and attachments (T-211, T-218).

Needed because both the review service (a changed email) and the attachment service (a changed
file) must take the admin's approval away the same way, and a module cannot import the other
without a cycle. Holds the one function that clears the sign-off and audits it.
"""

from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign
from app.core.models import User


def clear_signoff(db: Session, campaign: Campaign, actor: User, ip_address: str | None) -> None:
    """Revoke the admin sign-off so the admin must review the changed content again.

    Does nothing when there is no sign-off. Writes one audit event and leaves the commit to
    the caller.
    """
    if campaign.drafts_approved_at is None:
        return
    campaign.drafts_approved_at = None
    campaign.drafts_approved_by_id = None
    record(
        db,
        action=AuditAction.CAMPAIGN_DRAFTS_SIGNOFF_CLEARED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        ip_address=ip_address,
    )
