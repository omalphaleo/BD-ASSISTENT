"""Edit unsent emails of a paused campaign, and the admin approval that unlocks resume.

Needed because a rep who spots a defect (wrong text, wrong subject) after pausing must be able to
fix the emails still waiting, but a corrected email must not go out unreviewed. Every edit and
lead removal needs a reason and is recorded with its before and after (pause_governance, T-253).
The rep then submits the changes with an overall note: the campaign moves to
"pending_admin_approval" and resume stays refused (campaign_control.resume_campaign) until an
admin approves (after the nine checks re-run on every edited email), which returns the campaign to
"paused"; a rejection also returns it to "paused", with feedback. Only held emails can be edited:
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
    DraftValidationStatus,
    EmailDraft,
    EmailSequence,
    ValidatorCheck,
)
from app.campaigns.pause_models import (
    CampaignPauseChange,
    CampaignPauseSession,
    PauseChangeKind,
    PauseChangeStatus,
    PauseSessionStatus,
)
from app.campaigns.review_schemas import EmailAiAssistRequest, EmailAiAssistResponse
from app.campaigns.services import CampaignNotFoundError, can_view_campaign
from app.campaigns.wiring import DraftingEngine
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import (
    Permission,
    PermissionDeniedError,
    has_permission,
    is_owner,
)
from app.notifications.services import notify_changes_decided, notify_changes_submitted
from app.outreach import pause_governance
from app.outreach.campaign_control import CampaignStateError, load_controllable_campaign
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.pause_schemas import PauseReviewResponse
from app.outreach.sending import OPEN_STATUSES

EDITABLE_CAMPAIGN_STATUSES = (CampaignStatus.PAUSED, CampaignStatus.PENDING_ADMIN_APPROVAL)
# A lead can only be removed while the campaign is paused (T-342): nothing is being sent then,
# so no email can be claimed between the check and the delete.
LEAD_REMOVABLE_CAMPAIGN_STATUSES = (CampaignStatus.PAUSED,)
# An email in one of these states has reached, or is reaching, the recipient: the lead can no
# longer be taken out because the contact (and its cooling-off) already happened.
DISPATCHED_STATUSES = (OutreachMessageStatus.SENDING, OutreachMessageStatus.SENT)


class NoChangesToSubmitError(CampaignStateError):
    """Submit refused: nothing was edited or removed while paused, so nothing needs approval."""


class DraftValidationFailedError(Exception):
    """Approval refused: an edited email fails the nine checks; carries how many drafts fail."""

    def __init__(self, failing_drafts: int) -> None:
        super().__init__("an edited email fails validation")
        self.failing_drafts = failing_drafts


class RepChangesNeedSubmissionError(CampaignStateError):
    """Admin finalize refused: the pause holds changes a rep made, which must go through review."""


class MessageNotFoundError(Exception):
    """No such queue message in this campaign."""


class ChangeNotFoundError(Exception):
    """No such changed item in the campaign's submitted pause review."""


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
        PermissionDeniedError: an admin (read-only).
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
    change_reason: str,
    ip_address: str | None = None,
) -> CampaignStatus:
    """Edit AI sections of one held email like Draft Review does; the campaign then needs approval.

    The composer rebuilds the text and the checks re-run (review.edit_unsent_step). Every real
    change is recorded in the pause session with its baseline and `change_reason` (T-253); the
    rep submits the changes later (`submit_changes`). An edit after a submission or rejection
    reopens the session. The whole change is one transaction. An edit that changes nothing has no
    side effects.

    Raises:
        MissingNoteError: the change reason is blank.
        PermissionDeniedError: an admin (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused (or already waiting for approval).
        MessageNotFoundError: the message is not in this campaign.
        MessageNotEditableError: the message is not held.
        SectionNotEditableError: a section is fixed or unknown for that email.
    """
    pause_governance.require_note(change_reason)  # before any lock or write
    campaign, message, draft = _load_editable_message(db, actor, campaign_id, message_id)
    baseline = {str(k): str(v) for k, v in dict(draft.ai_sections).items()}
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
        _track_email_edit(
            db,
            actor,
            campaign,
            draft,
            baseline=baseline,
            current={str(k): str(v) for k, v in dict(draft.ai_sections).items()},
            change_reason=change_reason,
            message_id=message.id,
            fields=sorted(ai_sections),
            ip_address=ip_address,
        )
    db.commit()
    return campaign.status


def _track_email_edit(
    db: Session,
    actor: User,
    campaign: Campaign,
    draft: EmailDraft,
    *,
    baseline: dict[str, str],
    current: dict[str, str],
    change_reason: str,
    message_id: uuid.UUID,
    fields: list[str],
    ip_address: str | None,
) -> None:
    """Record one real email edit in the pause session and audit it (no commit).

    Also takes a submitted campaign back to plain "paused": new text invalidates the submission
    the admin was about to review.
    """
    session = pause_governance.ensure_session(db, campaign, actor)
    pause_governance.reopen_for_edit(session)
    campaign.status = CampaignStatus.PAUSED
    lead = db.scalars(
        select(CampaignLead)
        .join(EmailSequence, EmailSequence.campaign_lead_id == CampaignLead.id)
        .where(EmailSequence.id == draft.sequence_id)
    ).one()
    pause_governance.record_email_edit(
        db,
        session,
        actor,
        draft=draft,
        person_id=lead.person_id,
        campaign_lead_id=lead.id,
        baseline_sections=baseline,
        current_sections=current,
        reason=change_reason,
    )
    record(
        db,
        action=AuditAction.CAMPAIGN_MESSAGE_EDITED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"message_id": str(message_id), "fields": fields},
        ip_address=ip_address,
    )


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
        PermissionDeniedError: an admin (read-only).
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
        PermissionDeniedError: an admin (read-only).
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
    change_reason: str,
    ip_address: str | None = None,
) -> EditResult:
    """Change the subject and body of one held email; the change is recorded for admin approval.

    An edit that changes nothing is accepted without side effects (no status change, no audit).
    The review shows this kind of edit as the sections "subject" and "body".

    Raises:
        MissingNoteError: the change reason is blank.
        PermissionDeniedError: an admin (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused (or already waiting for approval).
        MessageNotFoundError: the message is not in this campaign.
        MessageNotEditableError: the message is not held.
    """
    pause_governance.require_note(change_reason)
    campaign, message, draft = _load_editable_message(db, actor, campaign_id, message_id)

    changed = [
        name
        for name, old, new in (("subject", draft.subject, subject), ("body", draft.body, body))
        if old != new
    ]
    if not changed:
        return EditResult(status=campaign.status, changed_fields=[])

    baseline = {"subject": draft.subject or "", "body": draft.body or ""}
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
    _track_email_edit(
        db,
        actor,
        campaign,
        draft,
        baseline=baseline,
        current={"subject": subject, "body": body},
        change_reason=change_reason,
        message_id=message.id,
        fields=changed,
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
    change_reason: str,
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

    The removal is recorded in the pause session with its mandatory reason and the steps that
    were deleted (T-253), so the admin sees it in the review; it counts as a change that must be
    submitted and approved before resume, even though it can only reduce what is sent. If it
    leaves a paused campaign with nothing to send, the campaign completes. Only a paused campaign
    allows it (T-342).

    Raises:
        MissingNoteError: the change reason is blank.
        PermissionDeniedError: an admin (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        CampaignStateError: the campaign is not paused.
        MessageNotFoundError: the message is not in this campaign.
        LeadAlreadyContactedError: an email of the lead was sent or is being sent.
    """
    pause_governance.require_note(change_reason)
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
    # Record before the delete: the label and draft ids vanish with the cascade (T-253).
    draft_rows = db.execute(
        select(EmailDraft.id, EmailDraft.step).where(EmailDraft.sequence_id == sequence_id)
    ).all()
    session = pause_governance.ensure_session(db, campaign, actor)
    pause_governance.reopen_for_edit(session)
    pause_governance.record_lead_removal(
        db,
        session,
        actor,
        campaign_lead_id=campaign_lead_id,
        person_id=person_id,
        draft_ids=[draft_id for draft_id, _ in draft_rows],
        removed_steps=[STEPS.index(step) + 1 for _, step in draft_rows],
        reason=change_reason,
    )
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


def submit_changes(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    overall_change_note: str,
    *,
    ip_address: str | None = None,
) -> CampaignStatus:
    """Send the paused campaign's recorded changes to an admin (T-253).

    The campaign moves to "pending_admin_approval" and resume stays refused until an admin
    decides. The admins get an in-app alert (no email until M6).

    Raises:
        MissingNoteError: the overall change note is blank.
        PermissionDeniedError: an admin (read-only).
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
        NoChangesToSubmitError: nothing was edited or removed during this pause.
        CampaignStateError: the campaign is not paused.
    """
    note = pause_governance.require_note(overall_change_note)
    campaign = load_controllable_campaign(db, actor, campaign_id)
    if campaign.status is not CampaignStatus.PAUSED:
        raise CampaignStateError
    session = pause_governance.live_session(db, campaign.id, lock=True)
    changes = pause_governance.count_undecided(db, session) if session else 0
    if session is None or changes == 0:
        raise NoChangesToSubmitError
    # Items sent back earlier go to the admin again; approved ones stay approved (T-367).
    for row in pause_governance.change_rows(db, session):
        if row.status is PauseChangeStatus.REJECTED:
            pause_governance.reset_decision(row)
    session.status = PauseSessionStatus.SUBMITTED
    session.overall_change_note = note
    session.submitted_by_id = actor.id
    session.submitted_at = now()
    # A resubmission after a rejection starts a fresh decision.
    session.reviewed_by_id = None
    session.reviewed_at = None
    session.admin_feedback = None
    campaign.status = CampaignStatus.PENDING_ADMIN_APPROVAL
    notify_changes_submitted(db, campaign)
    record(
        db,
        action=AuditAction.CAMPAIGN_CHANGES_SUBMITTED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"changes": changes},
        ip_address=ip_address,
    )
    db.commit()
    return campaign.status


def _load_pending(
    db: Session, actor: User, campaign_id: uuid.UUID
) -> tuple[Campaign, CampaignPauseSession]:
    """Lock a campaign waiting for approval and its submitted session, for an admin.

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
    session = pause_governance.live_session(db, campaign.id, lock=True)
    if session is None or session.status is not PauseSessionStatus.SUBMITTED:
        raise CampaignStateError
    return campaign, session


def _pending_rows(db: Session, session: CampaignPauseSession) -> list[CampaignPauseChange]:
    """The session's items that still wait for a decision (locked)."""
    return [
        row
        for row in pause_governance.change_rows(db, session, lock=True)
        if row.status is PauseChangeStatus.PENDING
    ]


def _revalidate(
    db: Session, actor: User, engine: DraftingEngine, rows: list[CampaignPauseChange]
) -> int:
    """Re-run the nine checks on the edited emails among `rows`; how many fail (D-086)."""
    return sum(
        review.revalidate_unsent_draft(db, actor, row.draft_id, engine)
        is DraftValidationStatus.FAILED
        for row in rows
        if row.kind is PauseChangeKind.EMAIL_EDIT and row.draft_id is not None
    )


def _resolve_session(
    db: Session,
    actor: User,
    campaign: Campaign,
    session: CampaignPauseSession,
    *,
    feedback: str | None = None,
) -> None:
    """Close the decision once no item is pending; otherwise leave the campaign waiting.

    All items approved: the session is approved and the campaign returns to paused so the rep
    can resume (D-015). Any item rejected: the session is "rejected" (the campaign is paused, the
    rep fixes only the rejected items and resubmits). `feedback` is the overall text shown in the
    banner (the admin's bulk feedback); without it a summary points at the per-item feedback.
    """
    rows = pause_governance.change_rows(db, session)
    if any(row.status is PauseChangeStatus.PENDING for row in rows):
        return
    rejected = sum(row.status is PauseChangeStatus.REJECTED for row in rows)
    campaign.status = CampaignStatus.PAUSED
    session.reviewed_by_id = actor.id
    session.reviewed_at = now()
    if rejected:
        session.status = PauseSessionStatus.REJECTED
        session.admin_feedback = feedback or (
            f"{rejected} of {len(rows)} changes were sent back; see the feedback on each one."
        )
    else:
        session.status = PauseSessionStatus.APPROVED
        session.admin_feedback = feedback
        session.closed_at = session.reviewed_at
    notify_changes_decided(db, campaign, approved=not rejected)


def _load_pending_item(
    db: Session, actor: User, campaign_id: uuid.UUID, change_id: uuid.UUID
) -> tuple[Campaign, CampaignPauseSession, CampaignPauseChange]:
    """Lock the submitted review and one of its undecided items, for an admin.

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        CampaignStateError: no changes are waiting for approval, or the item is already decided.
        ChangeNotFoundError: the item is not part of this campaign's pause review.
    """
    campaign, session = _load_pending(db, actor, campaign_id)
    row = db.get(CampaignPauseChange, change_id, with_for_update=True)
    if row is None or row.session_id != session.id:
        raise ChangeNotFoundError
    if row.status is not PauseChangeStatus.PENDING:
        raise CampaignStateError
    return campaign, session, row


def approve_change(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    change_id: uuid.UUID,
    engine: DraftingEngine,
    *,
    admin_feedback: str | None = None,
    ip_address: str | None = None,
) -> CampaignStatus:
    """An admin approves one changed item (T-367); the session resolves when none is pending.

    An edited email is re-validated first (the nine checks); one that still fails a blocking
    check stops the approval and nothing is written. Approving the last pending item returns the
    campaign to paused (or, if some item was rejected, sends the session back to the rep).

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        CampaignStateError: no changes are waiting for approval, or the item is already decided.
        ChangeNotFoundError: the item is not part of this campaign's pause review.
        DraftValidationFailedError: the edited email fails the nine checks (D-086).
    """
    campaign, session, row = _load_pending_item(db, actor, campaign_id, change_id)
    failing = _revalidate(db, actor, engine, [row])
    if failing:
        db.rollback()  # discard the re-run results; the stored ones stay as the rep left them
        raise DraftValidationFailedError(failing)
    row.status = PauseChangeStatus.APPROVED
    row.admin_feedback = (admin_feedback or "").strip() or None
    row.reviewed_by_id = actor.id
    row.reviewed_at = now()
    record(
        db,
        action=AuditAction.CAMPAIGN_CHANGE_ITEM_APPROVED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"change_id": str(row.id), "kind": row.kind.value},
        ip_address=ip_address,
    )
    db.flush()
    _resolve_session(db, actor, campaign, session)
    db.commit()
    return campaign.status


def reject_change(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    change_id: uuid.UUID,
    admin_feedback: str,
    *,
    ip_address: str | None = None,
) -> CampaignStatus:
    """An admin sends one changed item back with mandatory feedback (T-367).

    The rep fixes only the rejected item(s) and resubmits; approved items stay approved. A
    rejected lead removal cannot be undone (the lead is gone), so it is informational: the rep
    resubmits and the admin may approve it then.

    Raises:
        MissingNoteError: the feedback is blank.
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        CampaignStateError: no changes are waiting for approval, or the item is already decided.
        ChangeNotFoundError: the item is not part of this campaign's pause review.
    """
    feedback = pause_governance.require_note(admin_feedback)
    campaign, session, row = _load_pending_item(db, actor, campaign_id, change_id)
    row.status = PauseChangeStatus.REJECTED
    row.admin_feedback = feedback
    row.reviewed_by_id = actor.id
    row.reviewed_at = now()
    record(
        db,
        action=AuditAction.CAMPAIGN_CHANGE_ITEM_REJECTED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"change_id": str(row.id), "kind": row.kind.value, "feedback_chars": len(feedback)},
        ip_address=ip_address,
    )
    db.flush()
    _resolve_session(db, actor, campaign, session)
    db.commit()
    return campaign.status


def approve_changes(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    engine: DraftingEngine,
    *,
    admin_feedback: str | None = None,
    ip_address: str | None = None,
) -> CampaignStatus:
    """An admin approves every undecided item at once: checks re-run, campaign returns to paused.

    The rep resumes explicitly afterwards (D-015); approval never restarts sending. Every edited
    email still pending is re-validated first; one that still fails a blocking check stops the
    approval and nothing is written, so the rep must fix it and resubmit. Items an admin already
    rejected stay rejected, so the session then goes back to the rep.

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        CampaignStateError: no changes are waiting for approval.
        DraftValidationFailedError: an edited email fails the nine checks (D-086).
    """
    campaign, session = _load_pending(db, actor, campaign_id)
    rows = _pending_rows(db, session)
    failing = _revalidate(db, actor, engine, rows)
    if failing:
        db.rollback()  # discard the re-run results; the stored ones stay as the rep left them
        raise DraftValidationFailedError(failing)
    decided_at = now()
    for row in rows:
        row.status = PauseChangeStatus.APPROVED
        row.reviewed_by_id = actor.id
        row.reviewed_at = decided_at
    db.flush()
    _resolve_session(db, actor, campaign, session, feedback=admin_feedback)
    record(
        db,
        action=AuditAction.CAMPAIGN_CHANGES_APPROVED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"revalidated_drafts": len(rows)},
        ip_address=ip_address,
    )
    db.commit()
    return campaign.status


def reject_changes(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    admin_feedback: str,
    *,
    ip_address: str | None = None,
) -> CampaignStatus:
    """An admin sends every undecided item back: the campaign stays paused, the rep is told why.

    The rep can adjust and submit again; resume stays refused while changes remain unapproved.

    Raises:
        MissingNoteError: the feedback is blank.
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        CampaignStateError: no changes are waiting for approval.
    """
    feedback = pause_governance.require_note(admin_feedback)
    campaign, session = _load_pending(db, actor, campaign_id)
    decided_at = now()
    for row in _pending_rows(db, session):
        row.status = PauseChangeStatus.REJECTED
        row.admin_feedback = feedback
        row.reviewed_by_id = actor.id
        row.reviewed_at = decided_at
    db.flush()
    _resolve_session(db, actor, campaign, session, feedback=feedback)
    record(
        db,
        action=AuditAction.CAMPAIGN_CHANGES_REJECTED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"feedback_chars": len(feedback)},
        ip_address=ip_address,
    )
    db.commit()
    return campaign.status


def _admin_authored(db: Session, rows: list[CampaignPauseChange]) -> bool:
    """Whether every given change was made by an admin (no rep's work is being skipped)."""
    author_ids = {row.changed_by_id for row in rows}
    if not author_ids:
        return True
    roles = db.scalars(select(User.role).where(User.id.in_(author_ids))).all()
    return len(roles) == len(author_ids) and all(role is UserRole.ADMIN for role in roles)


def admin_finalize_changes(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    engine: DraftingEngine,
    *,
    overall_change_note: str | None = None,
    ip_address: str | None = None,
) -> CampaignStatus:
    """An admin approves and finalizes the pause changes they made themselves, in one step.

    No submission and no "pending_admin_approval": the nine checks re-run on every edited email
    (D-086; a failure answers 422 and changes nothing), then every undecided item and the session
    are marked approved by the admin and the campaign stays "paused" so Resume works (D-015).
    It is refused when any undecided change was made by a rep: those must be submitted and
    reviewed, so an admin cannot wave a rep's work through unseen (T-368).

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        CampaignStateError: the campaign is not paused.
        NoChangesToSubmitError: nothing is waiting to be finalized.
        RepChangesNeedSubmissionError: a rep made some of the changes.
        DraftValidationFailedError: an edited email fails the nine checks.
    """
    if not has_permission(actor, Permission.APPROVE_CAMPAIGN_CHANGES):
        raise PermissionDeniedError
    campaign = db.get(Campaign, campaign_id, with_for_update=True)
    if campaign is None:
        raise CampaignNotFoundError
    if campaign.status is not CampaignStatus.PAUSED:
        raise CampaignStateError
    session = pause_governance.live_session(db, campaign.id, lock=True)
    rows = (
        [
            row
            for row in pause_governance.change_rows(db, session, lock=True)
            if row.status is not PauseChangeStatus.APPROVED
        ]
        if session
        else []
    )
    if session is None or not rows:
        raise NoChangesToSubmitError
    if not _admin_authored(db, rows):
        raise RepChangesNeedSubmissionError
    failing = _revalidate(db, actor, engine, rows)
    if failing:
        db.rollback()  # discard the re-run results; the stored ones stay as the admin left them
        raise DraftValidationFailedError(failing)
    decided_at = now()
    for row in rows:
        row.status = PauseChangeStatus.APPROVED
        row.reviewed_by_id = actor.id
        row.reviewed_at = decided_at
    note = (overall_change_note or "").strip() or None
    session.overall_change_note = note
    session.submitted_by_id = actor.id
    session.submitted_at = decided_at
    session.reviewed_by_id = actor.id
    session.reviewed_at = decided_at
    session.admin_feedback = None
    session.status = PauseSessionStatus.APPROVED
    session.closed_at = decided_at
    if campaign.owner_id != actor.id:
        notify_changes_decided(db, campaign, approved=True)  # tell the owner what an admin did
    record(
        db,
        action=AuditAction.CAMPAIGN_CHANGES_SELF_APPROVED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"changes": len(rows), "note_chars": len(note or "")},
        ip_address=ip_address,
    )
    db.commit()
    return campaign.status


def get_pause_review(
    db: Session, viewer: User, campaign_id: uuid.UUID, *, include_unchanged: bool = False
) -> PauseReviewResponse:
    """The review of the campaign's latest pause: header, changed items only, decision.

    Read by the admin who decides and by the owning rep (feedback banner). The buttons are
    decided here so the browser holds no rule.

    Raises:
        PermissionDeniedError: the viewer's role may not view the outbox.
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    if not has_permission(viewer, Permission.VIEW_OUTBOX):
        raise PermissionDeniedError
    campaign = db.get(Campaign, campaign_id)
    if campaign is None or not can_view_campaign(viewer, campaign):
        raise CampaignNotFoundError
    session = pause_governance.latest_session(db, campaign.id)
    may_control = has_permission(viewer, Permission.CONTROL_CAMPAIGN_RUN) and (
        viewer.role is UserRole.ADMIN or is_owner(viewer, campaign.owner_id)
    )
    pending = campaign.status is CampaignStatus.PENDING_ADMIN_APPROVAL
    can_decide = pending and has_permission(viewer, Permission.APPROVE_CAMPAIGN_CHANGES)
    undecided = (
        [
            r
            for r in pause_governance.change_rows(db, session)
            if r.status != PauseChangeStatus.APPROVED
        ]
        if session is not None
        else []
    )
    has_changes = bool(undecided)
    # Admin flow (T-368): an admin on a paused campaign whose pending changes are all admins'.
    admin_flow = (
        has_permission(viewer, Permission.APPROVE_CAMPAIGN_CHANGES)
        and campaign.status is CampaignStatus.PAUSED
        and (
            session is None
            or session.status in (PauseSessionStatus.OPEN, PauseSessionStatus.REJECTED)
        )
        and _admin_authored(db, undecided)
    )
    can_finalize = (
        admin_flow
        and has_changes
        and session is not None
        and session.status
        in (
            PauseSessionStatus.OPEN,
            PauseSessionStatus.REJECTED,
        )
    )
    # A rep's draft (session still open or sent back) is private to that rep: an admin sees
    # the edits only once they are submitted (pending_admin_approval), never mid-edit.
    hide_drafts = (
        viewer.role is UserRole.ADMIN
        and not admin_flow
        and campaign.status is CampaignStatus.PAUSED
        and session is not None
        and session.status in (PauseSessionStatus.OPEN, PauseSessionStatus.REJECTED)
    )
    return pause_governance.build_review(
        db,
        campaign,
        session,
        include_unchanged=include_unchanged,
        hide_drafts=hide_drafts,
        admin_flow=admin_flow,
        can_admin_finalize=can_finalize,
        # An admin's own changes are finalized in one step, never submitted (T-368); only the
        # rep submits, so an admin never gets the button.
        can_submit=may_control
        and viewer.role is UserRole.REP
        and not admin_flow
        and campaign.status is CampaignStatus.PAUSED
        and has_changes
        and session is not None
        and session.status in (PauseSessionStatus.OPEN, PauseSessionStatus.REJECTED),
        can_approve=can_decide,
        can_reject=can_decide,
    )
