"""Campaign operation: start, pause, resume and the completion estimate (M5-A4).

Needed because a rep turns an approved campaign into queued messages only by an explicit
"Start sending" (decision 1, D-091), may pause it and must explicitly resume it (D-015), and wants
to know when it can finish under the limits before pressing start (D-083). Lives in outreach
because `campaigns` may not import it. Only the owning rep operates a campaign (decision 3);
admins may read the estimate. Every call re-checks permission and ownership, locks
the campaign row, writes one audit event with ids and counts only, and is safe to repeat: a
second start, pause or resume on the wrong state is refused and changes nothing.

Rules (M5-A4 plan, decisions 1 to 8):
- Start: approved -> running. Plans three messages per eligible lead (planning.py), stores the
  resolved mailbox on the campaign, and refuses when no lead can be planned.
- Pause: running -> paused. Needs a reason (stored in a pause session, T-253). Planned, scheduled
  and deferred messages become held and lose their slot and defer reason; a message already
  being sent finishes (A7 must not send held rows).
- Resume: paused -> running. Held messages become planned again from the next free 15-minute
  slot of the mailbox (or the chosen one), never at once. With no slot left in today's window the
  campaign stays paused and the rep is alerted. Refused while edits or removals of this pause are
  not yet approved by an admin (T-253).
- Estimate: a pure approximation that ignores other campaigns' load (decision 8).
"""

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EligibilityResult,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.campaigns.pause_models import (
    LIVE_SESSION_STATUSES,
    CampaignPauseSession,
    PauseSessionStatus,
)
from app.campaigns.services import CampaignNotFoundError, can_view_campaign
from app.campaigns.setting_override import parse_sequence_day_gaps
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import Permission, PermissionDeniedError, has_permission, is_owner
from app.leads.matching import person_identity_key
from app.leads.models import Person
from app.outreach import pause_governance
from app.outreach.calendar import (
    add_business_days,
    add_calendar_days_skip_weekend,
    follow_up_due,
    load_zone,
    local_to_utc,
    next_send_slot,
    parse_window_time,
    resolve_zone,
)
from app.outreach.campaign_settings import assert_launchable, get_effective_campaign_settings
from app.outreach.mailbox_busy import load_mailbox_day
from app.outreach.mailbox_gate import require_sendable
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.planning import (
    PREVIOUS_STEP,
    count_approved_leads,
    follow_up_gap_days,
    plan_messages,
    resolve_campaign_mailbox,
    staggered_slot,
)
from app.outreach.run_guard import hold_waiting_messages, notify_rep
from app.outreach.settings import SendingLimits, read_default_timezone
from app.outreach.start_slots import get_available_start_slots, validate_start_slot
from app.outreach.throttle import pick_gap

# First emails in these states still have to go out (the others are done or will never go).
FIRST_EMAIL_PENDING_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.HELD,
    OutreachMessageStatus.SENDING,
    OutreachMessageStatus.DEFERRED,
)
ESTIMATE_STATUSES: Final = (
    CampaignStatus.APPROVED,
    CampaignStatus.RUNNING,
    CampaignStatus.PAUSED,
    CampaignStatus.PENDING_ADMIN_APPROVAL,
)
MINUTES_PER_HOUR: Final = 60
STILL_PAUSED_STATUS: Final = "Still paused"
ONE_WEEK_DAYS: Final = 7  # BD's "full campaign within one week" target (D-029)

# Estimate warning and assumption codes (machine-readable; the screen words them).
WARNING_TARGET_NOT_MET: Final = "target_not_met"
WARNING_ONE_WEEK_UNREACHABLE: Final = "one_week_target_unreachable"
ASSUMPTION_IGNORES_OTHER_CAMPAIGNS: Final = "ignores_other_campaigns_load"
ASSUMPTION_DEFAULT_ZONE: Final = "uses_default_time_zone"


class CampaignStateError(Exception):
    """The campaign is not in the state this action needs (for example start on a draft)."""


class DraftsNotApprovedError(Exception):
    """Start or resume refused: no admin sign-off of the drafts and attachments (T-218)."""


class ApprovalsIncompleteError(Exception):
    """Schedule refused: an active lead is not Approved, or a pause approval is open (T-371)."""


class ApprovalPendingError(CampaignStateError):
    """Resume refused: unsent emails were edited and no admin has approved the changes yet."""


class ChangesNotApprovedError(ApprovalPendingError):
    """Resume refused: edits or removals made while paused still need an admin's approval."""


class NoPlannableLeadsError(Exception):
    """Start found no lead it could plan; carries the skipped counts so the rep sees why."""

    def __init__(self, skipped: dict[str, int]) -> None:
        super().__init__("no lead could be planned")
        self.skipped = skipped


@dataclass(frozen=True, slots=True)
class StartResult:
    """What start did: the new status, leads planned, rows created and leads skipped by reason."""

    status: CampaignStatus
    planned_leads: int
    created_messages: int
    skipped: dict[str, int]


@dataclass(frozen=True, slots=True)
class PauseResult:
    """What pause did: the new status and how many messages were held."""

    status: CampaignStatus
    held_messages: int


@dataclass(frozen=True, slots=True)
class ResumeResult:
    """What resume did: the new status and how many held messages were planned again.

    Attributes:
        status: RUNNING, or PAUSED when no slot was free.
        resumed_messages: Held messages planned again (0 when still paused).
        scheduled_start_at: The slot sending restarts from; None when nothing was due today.
        reason: Why the campaign stayed paused.
        notified: True when the rep was alerted about that reason.
    """

    status: CampaignStatus
    resumed_messages: int
    scheduled_start_at: datetime | None = None
    reason: str | None = None
    notified: bool = False


@dataclass(frozen=True, slots=True)
class Estimate:
    """The completion estimate of a campaign (an approximation, see `assumptions`).

    Attributes:
        status: The campaign's current status.
        remaining_first_emails: First emails still to send.
        daily_capacity: Emails per business day the mailbox limits allow.
        first_email_business_days: Business days needed to send every remaining first email.
        estimated_first_email_end: Date the last first email goes out, or None if none remain
            and none were sent.
        estimated_end_date: Date the last follow-up is due (step 3), or None as above.
        target_completion_date: The rep's wanted end date, if any.
        target_met: Whether the estimate meets the target; None when there is no target.
        sequence_calendar_days: Calendar days from a first email to its last follow-up.
        warnings: WARNING_* codes.
        assumptions: ASSUMPTION_* codes that the screen must show beside the dates.
    """

    status: CampaignStatus
    remaining_first_emails: int
    daily_capacity: int
    first_email_business_days: int
    estimated_first_email_end: date | None
    estimated_end_date: date | None
    target_completion_date: date | None
    target_met: bool | None
    sequence_calendar_days: int
    warnings: list[str]
    assumptions: list[str]


def _require(actor: User, permission: Permission) -> None:
    """Re-check a capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def _load_for_operation(db: Session, actor: User, campaign_id: uuid.UUID) -> Campaign:
    """Lock and return the actor's own campaign for start, pause or resume.

    Raises:
        PermissionDeniedError: an admin (read-only, decision 3).
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    _require(actor, Permission.OPERATE_CAMPAIGN)
    campaign = db.get(Campaign, campaign_id, with_for_update=True)
    if campaign is None or not is_owner(actor, campaign.owner_id):
        raise CampaignNotFoundError
    return campaign


def _load_for_run_control(db: Session, actor: User, campaign_id: uuid.UUID) -> Campaign:
    """Lock and return a campaign the actor may pause, resume or edit: its owner rep or an admin.

    An admin may control any rep's campaign (T-337); the action is audited under the admin.

    Raises:
        PermissionDeniedError: an admin (read-only) or a role without the capability.
        CampaignNotFoundError: no such campaign, or it is another rep's and the actor is no admin.
    """
    _require(actor, Permission.CONTROL_CAMPAIGN_RUN)
    campaign = db.get(Campaign, campaign_id, with_for_update=True)
    if campaign is None or not (actor.role is UserRole.ADMIN or is_owner(actor, campaign.owner_id)):
        raise CampaignNotFoundError
    return campaign


# Shared with campaign_changes.py (edit while paused), which needs the same owner-or-admin lock.
load_controllable_campaign = _load_for_run_control


def _record(
    db: Session,
    action: AuditAction,
    actor: User,
    campaign: Campaign,
    summary: dict[str, object],
    ip_address: str | None,
) -> None:
    """Write the audit event: ids and counts only, never recipient or lead details."""
    record(
        db,
        action=action,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary=summary,
        ip_address=ip_address,
    )


def count_unapproved_leads(db: Session, campaign_id: uuid.UUID) -> int:
    """Eligible leads whose sequence is not Approved (Ready, Needs Attention, Waiting, Rejected).

    Excluded leads are never sent, so they do not count; a removed lead has no row any more.
    """
    return (
        db.scalar(
            select(func.count(EmailSequence.id))
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(
                CampaignLead.campaign_id == campaign_id,
                CampaignLead.eligibility_result != EligibilityResult.EXCLUDED,
                EmailSequence.status != SequenceStatus.APPROVED,
            )
        )
        or 0
    )


def has_open_pause_approval(db: Session, campaign_id: uuid.UUID) -> bool:
    """Whether a pause session is still open, submitted or sent back for this campaign (T-371)."""
    return (
        db.scalar(
            select(CampaignPauseSession.id)
            .where(
                CampaignPauseSession.campaign_id == campaign_id,
                CampaignPauseSession.status.in_(LIVE_SESSION_STATUSES),
            )
            .limit(1)
        )
        is not None
    )


def has_approved_lead(db: Session, campaign_id: uuid.UUID) -> bool:
    """Whether at least one lead of the campaign is approved by the admin (T-224).

    Approval is per lead, so start and resume need one approved lead; only approved leads are
    planned and sent, whatever the other leads are doing.
    """
    return (
        db.scalar(
            select(EmailSequence.id)
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .where(
                CampaignLead.campaign_id == campaign_id,
                EmailSequence.status == SequenceStatus.APPROVED,
            )
            .limit(1)
        )
        is not None
    )


def start_campaign(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    *,
    ip_address: str | None = None,
    scheduled_start_at: datetime | None = None,
) -> StartResult:
    """Start sending an approved campaign (decision 1): plan its messages and set it running.

    Args:
        scheduled_start_at: A 15-minute slot from `start_slots.get_available_start_slots`; the
            first emails are queued from it onward. None starts now (the 30 s warm-up applies).

    Raises:
        InvalidStartSlotError: `scheduled_start_at` is not a currently available slot.
        PermissionDeniedError: an admin may not operate a campaign.
        CampaignNotFoundError: no such campaign, or it is another rep's.
        CampaignStateError: the campaign is not approved.
        DraftsNotApprovedError: no lead is approved by the admin (T-218, T-224).
        NoMailboxError / AmbiguousMailboxError: no single usable mailbox (decision 5).
        MailboxNotApprovedError: the resolved mailbox is not approved for sending (M7-B1).
        SettingOverrideBlockedError: custom sending settings are pending approval or rejected.
        ApprovalsIncompleteError: an active lead is not Approved or a pause approval is open.
        NoPlannableLeadsError: every lead was skipped; nothing is changed.
    """
    campaign = _load_for_operation(db, actor, campaign_id)
    if campaign.status is not CampaignStatus.APPROVED:
        raise CampaignStateError
    if not has_approved_lead(db, campaign.id):  # an edit or a changed file takes approval away
        raise DraftsNotApprovedError
    # Drafting and review were never blocked, but launching waits for the admin's decision on
    # custom sending settings (T-358).
    assert_launchable(campaign)
    # Scheduling waits for every active lead and every pause approval (T-371).
    if count_unapproved_leads(db, campaign.id) or has_open_pause_approval(db, campaign.id):
        raise ApprovalsIncompleteError
    mailbox = resolve_campaign_mailbox(db, campaign)
    # Also covers a campaign with no stored mailbox (its single owned mailbox is picked above)
    # and one revoked after assignment. Raised before anything is planned or written (M7-B1).
    require_sendable(mailbox)
    if scheduled_start_at is not None:
        # Checked on the server against the same list the screen showed, so a past, off-grid or
        # too-late time can never be submitted. plan_messages reads the stored slot.
        validate_start_slot(
            db,
            mailbox_id=mailbox.id,
            eligible_lead_count=count_approved_leads(db, campaign.id),
            scheduled_start_at=scheduled_start_at,
            limits=get_effective_campaign_settings(db, campaign),
        )
        campaign.scheduled_start_at = scheduled_start_at
    plan = plan_messages(db, campaign, mailbox)
    if plan.planned_leads == 0:
        # Nothing was written (a lead is counted as planned only when its rows exist), so the
        # campaign stays approved; the request's session closes and releases the row lock.
        raise NoPlannableLeadsError(plan.skipped)
    # Stored so a later change of the owner's mailboxes cannot re-route a running campaign.
    campaign.mailbox_id = mailbox.id
    campaign.status = CampaignStatus.RUNNING
    _record(
        db,
        AuditAction.CAMPAIGN_STARTED,
        actor,
        campaign,
        {
            "planned_leads": plan.planned_leads,
            "created_messages": plan.created_messages,
            "skipped": plan.skipped,
            "mailbox_id": str(mailbox.id),
            "scheduled_start_at": scheduled_start_at.isoformat() if scheduled_start_at else None,
        },
        ip_address,
    )
    db.commit()
    return StartResult(
        status=campaign.status,
        planned_leads=plan.planned_leads,
        created_messages=plan.created_messages,
        skipped=plan.skipped,
    )


def pause_campaign(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    *,
    pause_reason: str,
    ip_address: str | None = None,
) -> PauseResult:
    """Pause a running campaign: waiting messages become held and lose slot and defer reason.

    Opens the pause session that stores the mandatory reason (T-253); the audit event carries
    only the reason's length, never its text.

    Raises:
        MissingNoteError: the pause reason is blank.
        PermissionDeniedError: an admin may not pause a campaign.
        CampaignNotFoundError: no such campaign, or it is another rep's (admins see all).
        CampaignStateError: the campaign is not running.
    """
    pause_governance.require_note(pause_reason)
    campaign = _load_for_run_control(db, actor, campaign_id)
    if campaign.status is not CampaignStatus.RUNNING:
        raise CampaignStateError
    session = pause_governance.open_session(db, campaign, actor, pause_reason)
    held = hold_waiting_messages(db, campaign.id)
    campaign.status = CampaignStatus.PAUSED
    _record(
        db,
        AuditAction.CAMPAIGN_PAUSED,
        actor,
        campaign,
        {"held_messages": held, "reason_chars": len(session.pause_reason)},
        ip_address,
    )
    db.commit()
    return PauseResult(status=campaign.status, held_messages=held)


def _sent_at_by_step(
    db: Session, campaign_id: uuid.UUID
) -> dict[tuple[uuid.UUID, EmailStructureStep], datetime]:
    """When each step actually went out, per (sequence, step); only steps that were sent."""
    rows = db.execute(
        select(EmailDraft.sequence_id, EmailDraft.step, OutreachMessage.sent_at)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .where(OutreachMessage.campaign_id == campaign_id, OutreachMessage.sent_at.is_not(None))
    )
    return {
        (sequence_id, step): sent_at for sequence_id, step, sent_at in rows if sent_at is not None
    }


def _resume_due(
    step: EmailStructureStep,
    sequence_id: uuid.UUID,
    sent_at: dict[tuple[uuid.UUID, EmailStructureStep], datetime],
    current: datetime,
    zone: ZoneInfo,
    limits: SendingLimits,
) -> datetime:
    """When a held follow-up is due on resume, counting each gap from the step before it.

    The basis is the previous step's real send; when that step is still unsent, its own due time
    is used (so step 3 is never earlier than gap 2 + gap 3 after step 1), and when step 1 never
    went out the basis is `current`.
    """
    previous = PREVIOUS_STEP[step]
    basis = sent_at.get((sequence_id, previous))
    if basis is None:
        basis = (
            current
            if previous is EmailStructureStep.FIRST_EMAIL
            else _resume_due(previous, sequence_id, sent_at, current, zone, limits)
        )
    return follow_up_due(
        basis, follow_up_gap_days(limits, step), zone, parse_window_time(limits.window_start)
    )


def _chain_due_date(start: date, gaps: Sequence[int]) -> date:
    """The date of the last step when each gap counts from the previous step (weekend -> Monday).

    `gaps` are the follow-up gaps only, e.g. [3, 7] for "0,3,7": start + 3 days, then + 7 more.
    """
    due = start
    for gap in gaps:
        due = add_calendar_days_skip_weekend(due, gap)
    return due


def _next_free_slot(
    db: Session,
    campaign: Campaign,
    ready_emails: int,
    limits: SendingLimits,
    zone: ZoneInfo,
    current: datetime,
) -> tuple[datetime | None, str | None]:
    """The first free start slot left today on the campaign's mailbox, or why there is none.

    Reuses the Start slot list, so the window, the caps and every queued follow-up and campaign on
    the mailbox are honoured the same way. A batch over today's remaining daily cap is sized to
    what today can still take; the scheduler spreads the rest over later days (D-083).

    Args:
        ready_emails: Held messages that would be due today.

    Returns:
        (slot, None), or (None, reason).

    Raises:
        NoMailboxError / AmbiguousMailboxError: no single usable mailbox.
    """
    mailbox = resolve_campaign_mailbox(db, campaign)
    today = current.astimezone(zone).date()
    used, _ = load_mailbox_day(
        db,
        mailbox.id,
        local_to_utc(today, time(0, 0), zone),
        local_to_utc(today + timedelta(days=1), time(0, 0), zone),
    )
    # At least 1, so a used-up daily cap is reported as such and not as "no leads".
    batch = max(1, min(ready_emails, limits.mailbox_daily_cap - used))
    offered = get_available_start_slots(
        db,
        mailbox_id=mailbox.id,
        eligible_lead_count=batch,
        target_date=today,
        zone=zone,
        limits=limits,
    )
    if offered.slots:
        return offered.slots[0].start_at, None
    reason = offered.unavailable_reason
    if offered.start_now_available:  # time is left, but no quarter-hour mark to start on
        reason = (
            "No 15-minute start slot is left in today's sending window "
            f"({limits.window_start}-{limits.window_end})."
        )
    return None, f"{reason} Next sending day: {offered.next_available_date}."


def resume_campaign(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    *,
    ip_address: str | None = None,
    scheduled_start_at: datetime | None = None,
) -> ResumeResult:
    """Resume a paused campaign explicitly (D-015): held messages are planned again.

    Step 1 returns at the start slot. A follow-up returns at its business-day due time counted
    from step 1's actual send (or from now when step 1 never went out), but never earlier than
    the slot, so a long pause cannot release a burst of overdue emails. The slot is this call's,
    else one stored earlier that is still ahead, else the next free one today. With none, the
    campaign stays paused, the rep is alerted and the result carries the reason.

    Args:
        scheduled_start_at: A currently available 15-minute slot, or None to find the next one.

    Raises:
        InvalidStartSlotError: `scheduled_start_at` is not a currently available slot.
        PermissionDeniedError: an admin may not resume a campaign.
        CampaignNotFoundError: no such campaign, or it is another rep's (admins see all).
        CampaignStateError: the campaign is not paused.
        ChangesNotApprovedError: edits or removals made while paused are not approved yet.
        DraftsNotApprovedError: no lead is approved by the admin (T-218, T-224).
        NoMailboxError / AmbiguousMailboxError: a slot is needed and no single mailbox is usable.
    """
    campaign = _load_for_run_control(db, actor, campaign_id)
    if campaign.status is CampaignStatus.PENDING_ADMIN_APPROVAL:
        # Edited while paused: an admin must approve the changes first (execution monitor).
        raise ApprovalPendingError
    if campaign.status is not CampaignStatus.PAUSED:
        raise CampaignStateError
    pause = pause_governance.live_session(db, campaign.id, lock=True)
    if pause is not None:
        if pause_governance.count_changes(db, pause) > 0:
            # Recorded edits or removals that no admin approved (never submitted, or sent back).
            raise ChangesNotApprovedError
    if not has_approved_lead(db, campaign.id):  # files changed while paused: approve again
        raise DraftsNotApprovedError
    current = now()
    # Warm-up: nothing goes out for 25 to 30 s after Resume, so a defect can still be caught.
    earliest = current + pick_gap()
    limits = get_effective_campaign_settings(db, campaign)
    window_start = parse_window_time(limits.window_start)
    window_end = parse_window_time(limits.window_end)
    default_zone = load_zone(read_default_timezone(db))
    sent_at = _sent_at_by_step(db, campaign.id)
    held = list(
        db.execute(
            select(OutreachMessage, EmailDraft.step, EmailDraft.sequence_id)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                OutreachMessage.campaign_id == campaign.id,
                OutreachMessage.status == OutreachMessageStatus.HELD,
            )
            # The old planned time keeps the lead order the plan (and the scheduler) used.
            .order_by(OutreachMessage.planned_for, OutreachMessage.created_at, OutreachMessage.id)
        )
    )
    # Follow-ups counted from a real send can already be due today; the others are days away.
    day_end = local_to_utc(
        current.astimezone(default_zone).date() + timedelta(days=1), time(0, 0), default_zone
    )
    ready_today = sum(
        1
        for _, step, sequence_id in held
        if step is EmailStructureStep.FIRST_EMAIL
        or _resume_due(step, sequence_id, sent_at, current, default_zone, limits) < day_end
    )
    if scheduled_start_at is not None:
        held_first_emails = sum(1 for _, step, _ in held if step is EmailStructureStep.FIRST_EMAIL)
        validate_start_slot(
            db,
            mailbox_id=resolve_campaign_mailbox(db, campaign).id,
            eligible_lead_count=held_first_emails,
            scheduled_start_at=scheduled_start_at,
            limits=limits,
        )
        campaign.scheduled_start_at = scheduled_start_at
    elif ready_today and (
        campaign.scheduled_start_at is None or campaign.scheduled_start_at <= current
    ):
        slot, reason = _next_free_slot(db, campaign, ready_today, limits, default_zone, current)
        if slot is None:
            assert reason is not None
            notified = notify_rep(db, campaign, STILL_PAUSED_STATUS, reason, once=True)
            db.commit()
            return ResumeResult(
                status=campaign.status, resumed_messages=0, reason=reason, notified=notified
            )
        campaign.scheduled_start_at = slot
    if pause is not None:
        # Nothing changed during this pause: the plain resume flow applies (T-253).
        pause.status = PauseSessionStatus.NO_CHANGES
        pause.closed_at = now()
    if campaign.scheduled_start_at is not None:
        earliest = max(earliest, campaign.scheduled_start_at)  # a past slot changes nothing
    people = {
        person.id: person
        for person in db.scalars(
            select(Person).where(Person.id.in_({m.person_id for m, _, _ in held}))
        )
    }
    # Every step is spaced one send gap apart per step (the gap the sender enforces), so the
    # monitor shows a distinct time per email instead of the same "sends in Ns" on all, and a
    # time past the window rolls to the next window start (planning.staggered_slot).
    last_slot: dict[EmailStructureStep, datetime] = {}
    for message, step, sequence_id in held:
        message.status = OutreachMessageStatus.PLANNED
        message.scheduled_for = None
        message.defer_reason = None
        person = people[message.person_id]
        zone = resolve_zone(person.timezone, person.country, default_zone).zone
        if step is EmailStructureStep.FIRST_EMAIL:
            ready = earliest
        else:
            due = _resume_due(step, sequence_id, sent_at, current, zone, limits)
            ready = max(due, earliest)
        slot = staggered_slot(ready, last_slot.get(step), zone, window_start, window_end)
        last_slot[step] = slot
        message.planned_for = slot
    campaign.status = CampaignStatus.RUNNING
    _record(
        db,
        AuditAction.CAMPAIGN_RESUMED,
        actor,
        campaign,
        {"resumed_messages": len(held)},
        ip_address,
    )
    db.commit()
    start_at = campaign.scheduled_start_at
    return ResumeResult(
        status=campaign.status,
        resumed_messages=len(held),
        scheduled_start_at=start_at if start_at is not None and start_at > current else None,
    )


def daily_send_capacity(limits: SendingLimits) -> int:
    """First emails one mailbox can send on one business day under the limits (D-083).

    The smaller of the daily cap and the hourly cap times the whole hours in the window. Pure, so
    the scheduler (A5) can reuse it instead of copying the arithmetic.
    """
    start = parse_window_time(limits.window_start)
    end = parse_window_time(limits.window_end)
    window_minutes = (end.hour * MINUTES_PER_HOUR + end.minute) - (
        start.hour * MINUTES_PER_HOUR + start.minute
    )
    window_hours = max(window_minutes // MINUTES_PER_HOUR, 0)
    return min(limits.mailbox_daily_cap, limits.mailbox_hourly_cap * window_hours)


def business_days_to_send(
    company_counts: Sequence[int], daily_capacity: int, company_daily_cap: int
) -> int:
    """Business days needed to send one email per lead, honouring both caps (D-083).

    Args:
        company_counts: Leads per company (a lead without a company is a company of one).
        daily_capacity: Emails the mailbox can send per business day.
        company_daily_cap: At most this many people of one company are contacted per day.

    Returns:
        The number of business days; 0 when there is nothing to send.
    """
    remaining = [count for count in company_counts if count > 0]
    days = 0
    while remaining:
        days += 1
        room = daily_capacity
        for index, count in enumerate(remaining):
            take = min(count, company_daily_cap, room)
            remaining[index] -= take
            room -= take
            if room == 0:
                break
        remaining = [count for count in remaining if count > 0]
    return days


def _company_counts(leads: Sequence[tuple[uuid.UUID | None, str]]) -> list[int]:
    """People per company; a lead with no company counts as a company of its own.

    Each item is (company id, identity key). Leads that share a company and an identity key are
    one person for the company cap (T-354), so they are counted once, as the scheduler does.
    """
    distinct_people = {lead for lead in leads if lead[0] is not None}
    known = Counter(company_id for company_id, _ in distinct_people)
    unknown = sum(1 for company_id, _ in leads if company_id is None)
    return [*known.values(), *([1] * unknown)]


def _remaining_company_ids(db: Session, campaign: Campaign) -> list[tuple[uuid.UUID | None, str]]:
    """(company, identity key) of each lead whose first email is still to send (decision 8)."""
    columns = (Person.company_id, Person.first_name, Person.last_name, Person.id)
    if campaign.status is CampaignStatus.APPROVED:
        statement = (
            select(*columns)
            .join(CampaignLead, CampaignLead.person_id == Person.id)
            .join(EmailSequence, EmailSequence.campaign_lead_id == CampaignLead.id)
            .where(
                CampaignLead.campaign_id == campaign.id,
                EmailSequence.status == SequenceStatus.APPROVED,
            )
        )
    else:
        statement = (
            select(*columns)
            .join(OutreachMessage, OutreachMessage.person_id == Person.id)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                OutreachMessage.campaign_id == campaign.id,
                EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
                OutreachMessage.status.in_(FIRST_EMAIL_PENDING_STATUSES),
            )
        )
    return [
        (company_id, person_identity_key(first_name, last_name, person_id))
        for company_id, first_name, last_name, person_id in db.execute(statement)
    ]


def estimate_campaign(db: Session, actor: User, campaign_id: uuid.UUID) -> Estimate:
    """Estimate when the campaign can finish, and warn when the target date cannot be met.

    An approximation (decision 8): it spreads the remaining first emails over business days with
    the mailbox and company caps, then adds the last follow-up's calendar-day offset (rolling
    weekends forward to Monday). It ignores other campaigns' queued load and uses the default zone
    for the calendar, and says so. Read-only for admins (VIEW_OUTBOX); a rep sees
    only their own campaigns.

    Raises:
        PermissionDeniedError: the actor may not view the outbox.
        CampaignNotFoundError: no such campaign, or it is another rep's.
        CampaignStateError: the campaign is not approved, running or paused.
    """
    _require(actor, Permission.VIEW_OUTBOX)
    campaign = db.get(Campaign, campaign_id)
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    if campaign.status not in ESTIMATE_STATUSES:
        raise CampaignStateError

    limits = get_effective_campaign_settings(db, campaign)
    follow_up_gaps = parse_sequence_day_gaps(limits.sequence_day_gaps)[1:]  # step 1 is day 0
    zone = load_zone(read_default_timezone(db))
    window_start = parse_window_time(limits.window_start)
    window_end = parse_window_time(limits.window_end)
    capacity = daily_send_capacity(limits)
    remaining_leads = _remaining_company_ids(db, campaign)
    remaining = _company_counts(remaining_leads)
    remaining_total = len(remaining_leads)  # emails to send: every lead, also same-name ones
    days = business_days_to_send(remaining, capacity, limits.company_daily_cap) if capacity else 0

    current = now()
    first_day = next_send_slot(current, zone, window_start, window_end).astimezone(zone).date()
    first_end: date | None = add_business_days(first_day, days - 1) if days else None
    latest_sent = db.scalar(
        select(func.max(OutreachMessage.sent_at))
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .where(
            OutreachMessage.campaign_id == campaign.id,
            EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
        )
    )
    if latest_sent is not None:
        sent_day = latest_sent.astimezone(zone).date()
        first_end = sent_day if first_end is None else max(first_end, sent_day)
    # Each gap counts from the previous step ("0,3,7": +3 days, then +7 more), weekends -> Monday.
    end_date = _chain_due_date(first_end, follow_up_gaps) if first_end is not None else None

    # D-029 flag: a first email on `first_day` has its last follow-up this many calendar days later.
    sequence_days = (_chain_due_date(first_day, follow_up_gaps) - first_day).days

    target = campaign.target_completion_date
    target_met = None if target is None or end_date is None else end_date <= target
    warnings = []
    if target_met is False:
        warnings.append(WARNING_TARGET_NOT_MET)
    if sequence_days > ONE_WEEK_DAYS:
        warnings.append(WARNING_ONE_WEEK_UNREACHABLE)
    return Estimate(
        status=campaign.status,
        remaining_first_emails=remaining_total,
        daily_capacity=capacity,
        first_email_business_days=days,
        estimated_first_email_end=first_end,
        estimated_end_date=end_date,
        target_completion_date=target,
        target_met=target_met,
        sequence_calendar_days=sequence_days,
        warnings=warnings,
        assumptions=[ASSUMPTION_IGNORES_OTHER_CAMPAIGNS, ASSUMPTION_DEFAULT_ZONE],
    )
