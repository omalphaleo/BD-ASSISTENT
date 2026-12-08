"""Edit unsent emails of a paused campaign, and the admin approval that unlocks resume.

Needed because a rep who spots a defect (wrong text, wrong subject) after pausing must be able to
fix the emails still waiting, but a corrected email must not go out unreviewed. Any edit moves the
campaign to "pending_admin_approval"; resume stays refused (campaign_control.resume_campaign)
until an admin approves, which returns the campaign to "paused". Only held emails can be edited:
a sent or sending email is history, and the sender never reads held rows, so a recipient who
already got the email can never get a second one from an edit. Every call re-checks permission,
locks the campaign row, and audits ids and field names only, never email text.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns import review
from app.campaigns.drafting import STEPS
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EmailDraft,
    EmailSequence,
    ValidatorCheck,
)
from app.campaigns.review_schemas import EmailAiAssistRequest, EmailAiAssistResponse
from app.campaigns.services import CampaignNotFoundError
from app.campaigns.wiring import DraftingEngine
from app.core.clock import now
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.outreach.campaign_control import CampaignStateError, load_controllable_campaign
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.sending import OPEN_STATUSES

EDITABLE_CAMPAIGN_STATUSES = (CampaignStatus.PAUSED, CampaignStatus.PENDING_ADMIN_APPROVAL)
# A lead can only be removed while the campaign is paused (T-342): nothing is being sent then,
# so no email can be claimed between the check and the delete.
LEAD_REMOVABLE_CAMPAIGN_STATUSES = (CampaignStatus.PAUSED,)
# An email in one of these states has reached, or is reaching, the recipient: the lead can no
# longer be taken out because the contact (and its cooling-off) already happened.
DISPATCHED_STATUSES = (OutreachMessageStatus.SENDING, OutreachMessageStatus.SENT)


class MessageNotFoundError(Exception):
    """No such queue message in this campaign."""


class LeadAlreadyContactedError(Exception):
    """An email of this lead was already sent (or is being sent), so it cannot be removed."""


class MessageNotEditableError(Exception):
    """The message is not held (it was sent, is being sent, failed or was cancelled)."""


@dataclass(frozen=True, slots=True)
class EditResult:
    """Outcome of an edit: the campaign's status and which fields really changed."""

    status: CampaignStatus
    changed_fields: list[str]


def _load_editable_message(
    db: Session, actor: User, campaign_id: uuid.UUID, message_id: uuid.UUID
) -> tuple[Campaign, OutreachMessage, EmailDraft]:
    """The paused campaign (owner or admin), one of its held messages and its draft (locked).

    Raises:
        PermissionDeniedError: a manager (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused (or already waiting for approval).
        MessageNotFoundError: the message is not in this campaign.
        MessageNotEditableError: the message is not held (sent, sending, failed or cancelled).
    """
    campaign = load_controllable_campaign(db, actor, campaign_id)
    if campaign.status not in EDITABLE_CAMPAIGN_STATUSES:
        raise CampaignStateError
    message = db.get(OutreachMessage, message_id, with_for_update=True)
    if message is None or message.campaign_id != campaign.id:
        raise MessageNotFoundError
    if message.status is not OutreachMessageStatus.HELD:
        raise MessageNotEditableError
    draft = db.scalars(select(EmailDraft).where(EmailDraft.id == message.draft_id)).one()
    return campaign, message, draft


def edit_unsent_sections(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    message_id: uuid.UUID,
    ai_sections: dict[str, str],
    engine: DraftingEngine,
    *,
    ip_address: str | None = None,
) -> CampaignStatus:
    """Edit AI sections of one held email like Draft Review does; the campaign then needs approval.

    The composer rebuilds the text and the checks re-run (review.edit_unsent_step). Any real
    change moves the campaign to "pending_admin_approval" (resume stays refused until an admin
    approves), and the whole change is one transaction. An edit that changes nothing has no
    side effects.

    Raises:
        PermissionDeniedError: a manager (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused (or already waiting for approval).
        MessageNotFoundError: the message is not in this campaign.
        MessageNotEditableError: the message is not held.
        SectionNotEditableError: a section is fixed or unknown for that email.
    """
    campaign, message, draft = _load_editable_message(db, actor, campaign_id, message_id)
    try:
        changed = review.edit_unsent_step(
            db,
            actor,
            draft.sequence_id,
            STEPS.index(draft.step) + 1,
            ai_sections,
            engine,
            ip_address=ip_address,
        )
    except review.SequenceNotFoundError as error:
        raise MessageNotFoundError from error
    if changed:
        campaign.status = CampaignStatus.PENDING_ADMIN_APPROVAL
        record(
            db,
            action=AuditAction.CAMPAIGN_MESSAGE_EDITED,
            actor_user_id=actor.id,
            object_type="campaign",
            object_id=str(campaign.id),
            summary={"message_id": str(message.id), "fields": sorted(ai_sections)},
            ip_address=ip_address,
        )
    db.commit()
    return campaign.status


def set_unsent_check_ignored(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    message_id: uuid.UUID,
    check: ValidatorCheck,
    ignored: bool,
    *,
    ip_address: str | None = None,
) -> None:
    """Ignore or restore one check of a held email from the monitor's Inspect window (T-352).

    Same rule as Draft Review (review.set_unsent_check_ignored): checks 1 and 9 and passing checks
    cannot be ignored. The text does not change, so the campaign needs no new admin approval.

    Raises:
        PermissionDeniedError: a manager (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused (or already waiting for approval).
        MessageNotFoundError: the message is not in this campaign.
        MessageNotEditableError: the message is not held.
        review.CheckNotIgnorableError: a hard-blocking or passing check.
    """
    _, _, draft = _load_editable_message(db, actor, campaign_id, message_id)
    try:
        review.set_unsent_check_ignored(
            db,
            actor,
            draft.sequence_id,
            STEPS.index(draft.step) + 1,
            check,
            ignored,
            ip_address=ip_address,
        )
    except review.SequenceNotFoundError as error:
        raise MessageNotFoundError from error
    db.commit()


def assist_unsent_message(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    message_id: uuid.UUID,
    body: EmailAiAssistRequest,
    engine: DraftingEngine,
) -> EmailAiAssistResponse:
    """AI suggestions for a held email's sections; nothing is saved and the campaign is unchanged.

    Raises:
        PermissionDeniedError: a manager (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's.
        CampaignStateError: the campaign is not paused (or already waiting for approval).
        MessageNotFoundError: the message is not in this campaign.
        MessageNotEditableError: the message is not held.
        SectionNotEditableError: a section is fixed or unknown for that email.
    """
    _, _, draft = _load_editable_message(db, actor, campaign_id, message_id)
    try:
        return review.assist_unsent_email(
            db, actor, draft.sequence_id, STEPS.index(draft.step) + 1, body, engine
        )
    except review.SequenceNotFoundError as error:
        raise MessageNotFoundError from error


def edit_unsent_message(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    subject: str,
    body: str,
    ip_address: str | None = None,
) -> EditResult:
    """Change the subject and body of one held email; the campaign then needs admin approval.

    An edit that changes nothing is accepted without side effects (no status change, no audit).

    Raises:
        PermissionDeniedError: a manager (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused (or already waiting for approval).
        MessageNotFoundError: the message is not in this campaign.
        MessageNotEditableError: the message is not held.
    """
    campaign, message, draft = _load_editable_message(db, actor, campaign_id, message_id)

    changed = [
        name
        for name, old, new in (("subject", draft.subject, subject), ("body", draft.body, body))
        if old != new
    ]
    if not changed:
        return EditResult(status=campaign.status, changed_fields=[])

    draft.edit_history = [
        *draft.edit_history,  # type: ignore[misc]  # JSONB list of earlier entries
        {
            "kind": "paused_edit",
            "at": now().isoformat(),
            "by": str(actor.id),
            "previous": {"subject": draft.subject, "body": draft.body},
        },
    ]
    draft.subject = subject
    draft.body = body
    campaign.status = CampaignStatus.PENDING_ADMIN_APPROVAL
    record(
        db,
        action=AuditAction.CAMPAIGN_MESSAGE_EDITED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"message_id": str(message.id), "fields": changed},
        ip_address=ip_address,
    )
    db.commit()
    return EditResult(status=campaign.status, changed_fields=changed)


@dataclass(frozen=True, slots=True)
class RemoveLeadResult:
    """Outcome of removing a lead: the campaign's status and how many queued emails went."""

    status: CampaignStatus
    removed_messages: int


def remove_lead(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    ip_address: str | None = None,
) -> RemoveLeadResult:
    """Take the lead of one queued email out of the campaign, with all its unsent emails.

    One transaction: the campaign row and every queue row of the lead are locked first, so the
    scheduler cannot claim an email between the check and the delete. Deleting the
    `campaign_leads` row cascades (database foreign keys) to the lead's sequence, drafts,
    validation results, all queue rows (First email, Follow-up 1, Follow-up 2), send attempts and
    outbox copies, so no pending job is left behind. The Selected, Eligible and Queued counts are
    computed from those tables, so they drop by themselves.

    Cooling-off needs no reset: `people.last_contacted_at` and the outbound touch are written
    only when an email is really sent (`sending.finalize_sent`), and removal is refused once any
    email was sent, so this campaign never changed the lead's cooling-off. Earlier campaigns'
    touches are untouched, which is exactly "restore the previous state".

    Removal needs no admin approval (unlike an edit): it can only reduce what is sent. If it
    leaves a paused campaign with nothing to send, the campaign completes. Only a paused campaign
    allows it (T-342).

    Raises:
        PermissionDeniedError: a manager (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused.
        MessageNotFoundError: the message is not in this campaign.
        LeadAlreadyContactedError: an email of the lead was sent or is being sent.
    """
    campaign = load_controllable_campaign(db, actor, campaign_id)
    if campaign.status not in LEAD_REMOVABLE_CAMPAIGN_STATUSES:
        raise CampaignStateError
    opened = db.execute(
        select(EmailSequence.id, EmailSequence.campaign_lead_id, CampaignLead.person_id)
        .join(EmailDraft, EmailDraft.sequence_id == EmailSequence.id)
        .join(OutreachMessage, OutreachMessage.draft_id == EmailDraft.id)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(OutreachMessage.id == message_id, OutreachMessage.campaign_id == campaign.id)
    ).first()
    if opened is None:
        raise MessageNotFoundError
    sequence_id, campaign_lead_id, person_id = opened
    # Lock every queue row of the lead; a row the scheduler claimed first shows as `sending`.
    messages = list(
        db.scalars(
            select(OutreachMessage)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                EmailDraft.sequence_id == sequence_id, OutreachMessage.campaign_id == campaign.id
            )
            .with_for_update()
        )
    )
    if any(message.status in DISPATCHED_STATUSES for message in messages):
        raise LeadAlreadyContactedError
    db.execute(delete(CampaignLead).where(CampaignLead.id == campaign_lead_id))
    db.expire_all()  # the cascade removed rows the session still holds
    record(
        db,
        action=AuditAction.CAMPAIGN_LEAD_REMOVED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"person_id": str(person_id), "removed_messages": len(messages)},
        ip_address=ip_address,
    )
    db.flush()
    # Nothing left to send or resume: finish the campaign instead of leaving an empty pause that
    # a resume would turn into a "running" campaign with no work.
    still_open = db.scalar(
        select(
            exists().where(
                OutreachMessage.campaign_id == campaign.id,
                OutreachMessage.status.in_(OPEN_STATUSES),
            )
        )
    )
    if not still_open:
        campaign.status = CampaignStatus.COMPLETED
    db.commit()
    return RemoveLeadResult(status=campaign.status, removed_messages=len(messages))


def approve_changes(
    db: Session, actor: User, campaign_id: uuid.UUID, *, ip_address: str | None = None
) -> CampaignStatus:
    """An admin approves the edits: the campaign returns to paused and may be resumed.

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        CampaignStateError: no changes are waiting for approval.
    """
    if not has_permission(actor, Permission.APPROVE_CAMPAIGN_CHANGES):
        raise PermissionDeniedError
    campaign = db.get(Campaign, campaign_id, with_for_update=True)
    if campaign is None:
        raise CampaignNotFoundError
    if campaign.status is not CampaignStatus.PENDING_ADMIN_APPROVAL:
        raise CampaignStateError
    campaign.status = CampaignStatus.PAUSED
    record(
        db,
        action=AuditAction.CAMPAIGN_CHANGES_APPROVED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={},
        ip_address=ip_address,
    )
    db.commit()
    return campaign.status
