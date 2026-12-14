"""Read side of the campaign execution monitor: header, counters, job queue and activity log.

Needed so the monitor page can show a running campaign live (status, progress, the next send, one
row per queued email, who did what) without the browser grouping rows or deciding which button is
allowed (no business rules in the frontend). Read-only: the owning rep sees own campaigns,
managers and admins see all (Q-ROLES-03); another rep's campaign is "not found". The job queue
shows recipient addresses, so it needs the same VIEW_OUTBOX capability as the Outbox. The activity
log is built from the audit log, so it can never disagree with what really happened.
"""

import enum
import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.campaigns import review
from app.campaigns.drafting import STEPS
from app.campaigns.models import Campaign, CampaignStatus, EmailDraft
from app.campaigns.services import CampaignNotFoundError
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import Permission, has_permission, is_owner
from app.leads.models import Person, PersonEmail
from app.outreach.campaign_changes import (
    DISPATCHED_STATUSES,
    EDITABLE_CAMPAIGN_STATUSES,
    LEAD_REMOVABLE_CAMPAIGN_STATUSES,
)
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.monitor_schemas import (
    ActivityEntry,
    ActivityResponse,
    InspectResponse,
    InspectStep,
    MessageDetail,
    MonitorActions,
    MonitorCounts,
    MonitorResponse,
    QueueResponse,
    QueueRow,
)
from app.outreach.progress import load_visible_campaign
from app.outreach.throttle import SEND_GAP_MAX_SECONDS, SEND_GAP_MIN_SECONDS, SLOT_HORIZON

Status = OutreachMessageStatus
# Emails that still have to go out and are not paused (the "Queued" tab and counter).
QUEUED_STATUSES: Final = (Status.PLANNED, Status.SCHEDULED, Status.SENDING, Status.DEFERRED)
ACTIVITY_LIMIT: Final = 100
# The audit actions the activity log shows, with a plain-words label built by `_detail`.
ACTIVITY_ACTIONS: Final = (
    AuditAction.CAMPAIGN_STARTED,
    AuditAction.CAMPAIGN_PAUSED,
    AuditAction.CAMPAIGN_RESUMED,
    AuditAction.CAMPAIGN_MESSAGE_EDITED,
    AuditAction.CAMPAIGN_LEAD_REMOVED,
    AuditAction.CAMPAIGN_CHANGES_SUBMITTED,
    AuditAction.CAMPAIGN_CHANGES_APPROVED,
    AuditAction.CAMPAIGN_CHANGES_REJECTED,
)


class QueueFilter(enum.StrEnum):
    """The tabs of the job queue table."""

    ALL = "all"
    SENT = "sent"
    QUEUED = "queued"
    PAUSED = "paused"
    FAILED = "failed"


FILTER_STATUSES: Final[dict[QueueFilter, tuple[OutreachMessageStatus, ...]]] = {
    QueueFilter.SENT: (Status.SENT,),
    QueueFilter.QUEUED: QUEUED_STATUSES,
    QueueFilter.PAUSED: (Status.HELD,),
    QueueFilter.FAILED: (Status.FAILED,),
}


def _full_name(person: Person) -> str:
    """First and last name, whichever exist."""
    return " ".join(part for part in (person.first_name, person.last_name) if part)


def _may_control(actor: User, campaign: Campaign) -> bool:
    """Pause, resume, edit and remove-lead: the owner rep or any admin (T-337)."""
    return has_permission(actor, Permission.CONTROL_CAMPAIGN_RUN) and (
        actor.role is UserRole.ADMIN or is_owner(actor, campaign.owner_id)
    )


def _actions(actor: User, campaign: Campaign) -> MonitorActions:
    """The control buttons the actor may use for the campaign's current status."""
    owner_operates = _may_control(actor, campaign)
    return MonitorActions(
        can_pause=owner_operates and campaign.status is CampaignStatus.RUNNING,
        can_edit=owner_operates and campaign.status in EDITABLE_CAMPAIGN_STATUSES,
        can_approve=has_permission(actor, Permission.APPROVE_CAMPAIGN_CHANGES)
        and campaign.status is CampaignStatus.PENDING_ADMIN_APPROVAL,
        can_resume=owner_operates and campaign.status is CampaignStatus.PAUSED,
    )


def get_monitor(db: Session, viewer: User, campaign_id: uuid.UUID) -> MonitorResponse:
    """Header, counters, next send time and allowed actions of a campaign.

    Raises:
        PermissionDeniedError: the viewer's role may not view the outbox.
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    campaign = load_visible_campaign(db, viewer, campaign_id, Permission.VIEW_OUTBOX)
    by_status: dict[OutreachMessageStatus, int] = {
        status: count
        for status, count in db.execute(
            select(OutreachMessage.status, func.count())
            .where(OutreachMessage.campaign_id == campaign.id)
            .group_by(OutreachMessage.status)
        )
    }
    counts = MonitorCounts(
        total=sum(by_status.values()),
        sent=by_status.get(Status.SENT, 0),
        queued=sum(by_status.get(status, 0) for status in QUEUED_STATUSES),
        held=by_status.get(Status.HELD, 0),
        failed=by_status.get(Status.FAILED, 0),
        cancelled=by_status.get(Status.CANCELLED, 0),
    )
    next_send_at: datetime | None = None
    warming_up = False
    if campaign.status is CampaignStatus.RUNNING:
        next_send_at = db.scalar(
            select(func.min(OutreachMessage.scheduled_for)).where(
                OutreachMessage.campaign_id == campaign.id,
                OutreachMessage.status == Status.SCHEDULED,
            )
        )
        if next_send_at is None:
            # Right after Start or Resume the emails are still "planned" for the 25-30 s warm-up:
            # show that countdown at once instead of waiting for the next scheduler pass.
            next_send_at = db.scalar(
                select(func.min(OutreachMessage.planned_for)).where(
                    OutreachMessage.campaign_id == campaign.id,
                    OutreachMessage.status == Status.PLANNED,
                    OutreachMessage.planned_for <= now() + SLOT_HORIZON,
                )
            )
            warming_up = next_send_at is not None
    return MonitorResponse(
        campaign_id=campaign.id,
        name=campaign.name,
        status=campaign.status.value,
        counts=counts,
        next_send_at=next_send_at,
        warming_up=warming_up,
        server_now=now(),
        send_gap_min_seconds=SEND_GAP_MIN_SECONDS,
        send_gap_max_seconds=SEND_GAP_MAX_SECONDS,
        actions=_actions(viewer, campaign),
    )


def list_queue(
    db: Session,
    viewer: User,
    campaign_id: uuid.UUID,
    *,
    queue_filter: QueueFilter,
    limit: int,
    offset: int,
) -> QueueResponse:
    """One page of the campaign's emails, in the order they go out, for the chosen tab.

    Raises:
        PermissionDeniedError: the viewer's role may not view the outbox.
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    campaign = load_visible_campaign(db, viewer, campaign_id, Permission.VIEW_OUTBOX)
    conditions = [OutreachMessage.campaign_id == campaign.id]
    if queue_filter is not QueueFilter.ALL:
        conditions.append(OutreachMessage.status.in_(FILTER_STATUSES[queue_filter]))
    total = db.scalar(select(func.count()).select_from(OutreachMessage).where(*conditions)) or 0
    when = func.coalesce(
        OutreachMessage.sent_at, OutreachMessage.scheduled_for, OutreachMessage.planned_for
    )
    rows = db.execute(
        select(OutreachMessage, EmailDraft, Person, PersonEmail.address)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .join(Person, Person.id == OutreachMessage.person_id)
        .join(PersonEmail, PersonEmail.id == OutreachMessage.person_email_id)
        .where(*conditions)
        .order_by(when, OutreachMessage.id)
        .limit(limit)
        .offset(offset)
    ).all()
    editable_campaign = campaign.status in EDITABLE_CAMPAIGN_STATUSES
    items = [
        QueueRow(
            message_id=message.id,
            step=draft.step.value,
            recipient_name=_full_name(person),
            recipient_address=address,
            subject=draft.subject,
            status=message.status.value,
            defer_reason=message.defer_reason,
            when=message.sent_at or message.scheduled_for or message.planned_for,
            editable=editable_campaign and message.status is Status.HELD,
        )
        for message, draft, person, address in rows
    ]
    return QueueResponse(total=total, items=items)


def get_message(
    db: Session, viewer: User, campaign_id: uuid.UUID, message_id: uuid.UUID
) -> MessageDetail:
    """Subject and body of one queue email (inspect), with whether it can be edited now.

    Raises:
        PermissionDeniedError: the viewer's role may not view the outbox.
        CampaignNotFoundError: no such campaign or message, or it is another rep's.
    """
    campaign = load_visible_campaign(db, viewer, campaign_id, Permission.VIEW_OUTBOX)
    row = db.execute(
        select(OutreachMessage, EmailDraft, Person, PersonEmail.address)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .join(Person, Person.id == OutreachMessage.person_id)
        .join(PersonEmail, PersonEmail.id == OutreachMessage.person_email_id)
        .where(OutreachMessage.id == message_id, OutreachMessage.campaign_id == campaign.id)
    ).first()
    if row is None:
        raise CampaignNotFoundError
    message, draft, person, address = row
    return MessageDetail(
        message_id=message.id,
        step=draft.step.value,
        recipient_name=_full_name(person),
        recipient_address=address,
        status=message.status.value,
        subject=draft.subject,
        body=draft.body,
        editable=campaign.status in EDITABLE_CAMPAIGN_STATUSES and message.status is Status.HELD,
    )


def _detail(action: str, summary: dict[str, object] | None) -> str | None:
    """A short plain-words description from the audit summary (counts and field names only)."""
    data = summary or {}
    if action == AuditAction.CAMPAIGN_STARTED:
        return f"{data.get('created_messages', 0)} emails queued"
    if action == AuditAction.CAMPAIGN_PAUSED:
        return f"{data.get('held_messages', 0)} emails held"
    if action == AuditAction.CAMPAIGN_RESUMED:
        return f"{data.get('resumed_messages', 0)} emails resumed"
    if action == AuditAction.CAMPAIGN_MESSAGE_EDITED:
        fields = data.get("fields")
        return "edited " + ", ".join(fields) if isinstance(fields, list) else "edited an email"
    if action == AuditAction.CAMPAIGN_LEAD_REMOVED:
        return f"removed a lead and {data.get('removed_messages', 0)} unsent emails"
    if action == AuditAction.CAMPAIGN_CHANGES_SUBMITTED:
        return f"{data.get('changes', 0)} changes sent for approval"
    if action == AuditAction.CAMPAIGN_CHANGES_REJECTED:
        return "changes sent back by an admin"
    return None


def get_activity(db: Session, viewer: User, campaign_id: uuid.UUID) -> ActivityResponse:
    """The campaign's start, pause, edit, approval and resume events, newest first.

    Raises:
        PermissionDeniedError: the viewer's role may not view the outbox.
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    campaign = load_visible_campaign(db, viewer, campaign_id, Permission.VIEW_OUTBOX)
    rows = db.execute(
        select(AuditLog, User.email)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(
            AuditLog.object_type == "campaign",
            AuditLog.object_id == str(campaign.id),
            AuditLog.action.in_([action.value for action in ACTIVITY_ACTIONS]),
        )
        .order_by(AuditLog.occurred_at.desc(), AuditLog.id)
        .limit(ACTIVITY_LIMIT)
    ).all()
    return ActivityResponse(
        items=[
            ActivityEntry(
                at=event.occurred_at,
                action=event.action,
                actor_email=email,
                detail=_detail(event.action, event.summary),
            )
            for event, email in rows
        ]
    )


def get_inspect(
    db: Session, viewer: User, campaign_id: uuid.UUID, message_id: uuid.UUID
) -> InspectResponse:
    """The lead's whole three-step sequence for the inspect editor, with each step's queue state.

    Reuses the Draft Review view (`review.get_sequence`) so the monitor editor shows the same
    sections, checks and history. A step is editable only while its queue row is held and the
    campaign is paused or pending approval, so a sent step is always read-only.

    Raises:
        PermissionDeniedError: the viewer's role may not view the outbox.
        CampaignNotFoundError: no such campaign or message, or it is another rep's.
    """
    campaign = load_visible_campaign(db, viewer, campaign_id, Permission.VIEW_OUTBOX)
    opened = db.execute(
        select(EmailDraft.sequence_id, PersonEmail.address)
        .join(OutreachMessage, OutreachMessage.draft_id == EmailDraft.id)
        .join(PersonEmail, PersonEmail.id == OutreachMessage.person_email_id)
        .where(OutreachMessage.id == message_id, OutreachMessage.campaign_id == campaign.id)
    ).first()
    if opened is None:
        raise CampaignNotFoundError
    sequence_id, address = opened
    try:
        detail = review.get_sequence(db, viewer, sequence_id)
    except review.SequenceNotFoundError as error:
        raise CampaignNotFoundError from error
    queued = {
        STEPS.index(draft.step) + 1: message
        for message, draft in db.execute(
            select(OutreachMessage, EmailDraft)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                EmailDraft.sequence_id == sequence_id, OutreachMessage.campaign_id == campaign.id
            )
        )
    }
    editable_campaign = campaign.status in EDITABLE_CAMPAIGN_STATUSES
    steps = []
    for email in detail.emails:
        message = queued.get(email.step)
        steps.append(
            InspectStep(
                step=email.step,
                message_id=message.id if message else None,
                status=message.status.value if message else None,
                sent_at=message.sent_at if message else None,
                editable=editable_campaign
                and message is not None
                and message.status is Status.HELD,
                email=email,
            )
        )
    can_remove, remove_block_reason = _removal_state(viewer, campaign, list(queued.values()))
    return InspectResponse(
        sequence_id=sequence_id,
        recipient_name=detail.summary.lead_name,
        recipient_address=address,
        company_name=detail.summary.company_name,
        campaign_status=campaign.status.value,
        steps=steps,
        can_remove=can_remove,
        remove_block_reason=remove_block_reason,
    )


def _removal_state(
    viewer: User, campaign: Campaign, messages: list[OutreachMessage]
) -> tuple[bool, str | None]:
    """Whether "Remove lead" is usable, and why not (None reason with False = hide the button).

    The server repeats these checks when removing (`campaign_changes.remove_lead`); this only
    decides what the screen shows.
    """
    # Hidden unless the viewer controls the campaign and it is paused (T-342).
    if (
        not _may_control(viewer, campaign)
        or campaign.status not in LEAD_REMOVABLE_CAMPAIGN_STATUSES
    ):
        return False, None
    if any(message.status in DISPATCHED_STATUSES for message in messages):
        return False, "An email to this lead was already sent, so the lead cannot be removed."
    return True, None
