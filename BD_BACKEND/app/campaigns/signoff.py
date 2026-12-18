"""Per-lead approval state and the campaign status derived from it (T-211, T-218, T-222, T-224).

Needed because the review service (a changed email) and the attachment service (a changed file)
must take approval away the same way, and a module cannot import the other without a cycle.
Holds the function that derives the `approval_state` both logins read for one lead, the one that
clears a lead's approval, and the one that keeps the campaign status ("Waiting for Approval",
"Approved") in step with its leads, so the rep's button and the admin's table never disagree.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EligibilityResult,
    EmailSequence,
    SequenceStatus,
)
from app.core.models import User, UserRole

# approval_state values (the API contract; the frontend maps them to buttons and labels).
NOT_REQUESTED = "not_requested"
REQUESTED = "requested"
APPROVED = "approved"
CHANGES_REQUESTED = "changes_requested"

# Campaign statuses in which the approval flow decides the status; every other status (draft,
# generating, running, paused, completed, cancelled) is left alone.
APPROVAL_FLOW_STATUSES = (
    CampaignStatus.AWAITING_REVIEW,
    CampaignStatus.WAITING_FOR_APPROVAL,
    CampaignStatus.APPROVED,
)


def approval_state(sequence: EmailSequence) -> str:
    """The approval status of one lead: approved, requested, changes_requested or not_requested.

    Approved and waiting come from the sequence status. Feedback from the admin that has not yet
    been answered by a new request marks a lead that was sent back; it clears when the rep
    requests again.
    """
    if sequence.status is SequenceStatus.APPROVED:
        return APPROVED
    if sequence.status is SequenceStatus.WAITING_FOR_APPROVAL:
        return REQUESTED
    if sequence.approval_feedback:
        return CHANGES_REQUESTED
    return NOT_REQUESTED


def campaign_sequences(db: Session, campaign_id: uuid.UUID) -> list[EmailSequence]:
    """Every sequence of the campaign, oldest first."""
    return list(
        db.scalars(
            select(EmailSequence)
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(CampaignLead.campaign_id == campaign_id)
            .order_by(EmailSequence.id)
        )
    )


def refresh_campaign_status(db: Session, campaign: Campaign) -> None:
    """Set the campaign status from its leads: any waiting, else any approved, else in review.

    Only a campaign inside the approval flow changes (see APPROVAL_FLOW_STATUSES), so a running
    campaign stays running when one of its leads is edited. Flushes first so the rows changed by
    the caller are counted.
    """
    if campaign.status not in APPROVAL_FLOW_STATUSES:
        return
    db.flush()
    counts = dict(
        db.execute(
            select(EmailSequence.status, func.count())
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(CampaignLead.campaign_id == campaign.id)
            .group_by(EmailSequence.status)
        ).all()
    )
    if counts.get(SequenceStatus.WAITING_FOR_APPROVAL):
        campaign.status = CampaignStatus.WAITING_FOR_APPROVAL
    elif counts.get(SequenceStatus.APPROVED):
        campaign.status = CampaignStatus.APPROVED
    else:
        campaign.status = CampaignStatus.AWAITING_REVIEW


def is_fully_approved(db: Session, campaign_id: uuid.UUID) -> bool:
    """True when every active lead has an Approved sequence and at least one exists (T-202).

    Same rule the scheduling step applies (`outreach.campaign_control.count_unapproved_leads`
    and `has_approved_lead`): excluded leads are never sent, so they do not count, and every
    other lead's sequence must be Approved. It lives here because `campaigns` may not import
    `outreach` (the dependency direction in ARCHITECTURE.md); keep the two rules in step.
    Adding contacts is refused once this is true, because the admin has nothing left to decide.
    """
    counts = dict(
        db.execute(
            select(EmailSequence.status, func.count())
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(
                CampaignLead.campaign_id == campaign_id,
                CampaignLead.eligibility_result != EligibilityResult.EXCLUDED,
            )
            .group_by(EmailSequence.status)
        ).all()
    )
    approved = counts.pop(SequenceStatus.APPROVED, 0)
    return approved > 0 and not any(counts.values())


def _withdraw(sequence: EmailSequence, actor: User) -> bool:
    """Reset one lead's approval or request in memory; True when an approval was revoked.

    An approved lead goes back to Ready. An open request is withdrawn when the rep changes the
    email, but stays open when an admin edits while reviewing it.
    """
    if sequence.status is SequenceStatus.APPROVED:
        sequence.status = SequenceStatus.READY
        sequence.approval_requested_at = None
        sequence.approval_request_scope = None
        sequence.approval_request_note = None
        return True
    if sequence.status is SequenceStatus.WAITING_FOR_APPROVAL and actor.role is not UserRole.ADMIN:
        sequence.status = SequenceStatus.READY
        sequence.approval_requested_at = None
        sequence.approval_request_scope = None
        sequence.approval_request_note = None
    return False


def clear_lead_approval(
    db: Session,
    sequence: EmailSequence,
    campaign: Campaign,
    actor: User,
    ip_address: str | None,
) -> None:
    """Take away one lead's approval or request because its email changed (T-224).

    The rep must request approval again; one audit event records a revoked approval. Other leads
    are untouched. The campaign status is refreshed; the commit is left to the caller.
    """
    if _withdraw(sequence, actor):
        record(
            db,
            action=AuditAction.SEQUENCE_APPROVAL_CLEARED,
            actor_user_id=actor.id,
            object_type="email_sequence",
            object_id=str(sequence.id),
            ip_address=ip_address,
        )
    refresh_campaign_status(db, campaign)


def clear_campaign_approvals(
    db: Session, campaign: Campaign, actor: User, ip_address: str | None
) -> None:
    """Clear every lead's approval of the campaign because its attachment list changed (T-218).

    Attachments go out with every lead's first email, so a changed file list cannot stay approved
    for any lead. One audit event records how many approvals were revoked; nothing is written
    when no lead was approved. The commit is left to the caller.
    """
    revoked = sum(_withdraw(sequence, actor) for sequence in campaign_sequences(db, campaign.id))
    refresh_campaign_status(db, campaign)
    if revoked:
        record(
            db,
            action=AuditAction.CAMPAIGN_DRAFTS_SIGNOFF_CLEARED,
            actor_user_id=actor.id,
            object_type="campaign",
            object_id=str(campaign.id),
            summary={"revoked_leads": revoked},
            ip_address=ip_address,
        )
