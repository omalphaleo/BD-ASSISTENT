"""Planning: turn an approved campaign into queued messages, three per lead (M5-A4).

Needed because approval ends M4 with nothing queued, and the scheduler (A5) and the send pipeline
(A7) only act on `outreach_messages` rows. `plan_messages` creates one `planned` row per draft of
every approved sequence, for the campaign's mailbox and the person's exact work address. It is
idempotent (a draft that already has a row is left alone) and it never sends or schedules.

Rules (M5-A4 plan, decisions 4 to 6):
- Step 1 is planned one send gap (FIRST_EMAIL_DELAY) after the start time (the warm-up). Steps 2
  and 3 get a provisional `planned_for` counted from the PREVIOUS step's planned day, using the
  campaign's effective `sequence_day_gaps` ("0,3,7": +3 days, then +7 days, rolling weekends
  forward to Monday, D-082, T-358) because the real send times are unknown; A5 and A7 replace
  each from the previous step's actual send, and A5 considers a follow-up only after the step
  before it was sent. The limits come from get_effective_campaign_settings (an approved
  per-campaign override, else the global settings).
- The planned times of one step are staggered by SEND_INTERVAL in lead order (the order the
  scheduler uses), so the monitor shows distinct, realistic times instead of one shared instant.
  A time past the sending window rolls to the next window start (`staggered_slot`). Daily and
  hourly caps are not forecast here: the scheduler defers over-cap messages (D-083).
- The address is the primary usable work address, else the only usable work address. Several
  candidates without one clear choice are never guessed: the lead is skipped and counted.
- A lead that is ineligible at start (opt-out, reply, bounce, flags, contact limit, cooling-off,
  possible duplicate) is skipped and counted, never planned. The skip is not stored.
- Mailbox: the campaign's own, else the owner's single active mailbox (D-002, D-013).
"""

import uuid
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignLead, EmailDraft, EmailSequence, SequenceStatus
from app.campaigns.setting_override import parse_sequence_day_gaps
from app.compliance.contracts import EligibilityReason
from app.compliance.eligibility import build_context, check_eligibility
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.leads.models import EmailType, Person, PersonEmail
from app.outreach.calendar import (
    follow_up_due,
    load_zone,
    local_to_utc,
    next_send_slot,
    parse_window_time,
    resolve_zone,
)
from app.outreach.campaign_settings import get_effective_campaign_settings
from app.outreach.mailbox_busy import busy_blocks, load_mailbox_day, overlapping_block_end
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.settings import SendingLimits, read_default_timezone, read_sending_limits
from app.outreach.throttle import (
    GRAPH_SEND_OVERHEAD,
    SEND_GAP_MAX_SECONDS,
    SEND_INTERVAL,
    SLOT_HORIZON,
)

# Reasons a lead is skipped at start (machine-readable, shown by the start result and A8).
# The first email waits one send gap after Start (the warm-up) so a rep can still pause or spot a
# mistake right away (same bound as the send gap, throttle.py).
FIRST_EMAIL_DELAY: Final = timedelta(seconds=SEND_GAP_MAX_SECONDS)
# Queue rows that still occupy a future send slot of their mailbox.
WAITING_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.DEFERRED,
    OutreachMessageStatus.SCHEDULED,
)
# How many sending days a follow-up may roll forward looking for a free mailbox slot.
MAX_FOLLOW_UP_DAYS_AHEAD: Final = 14
SKIP_INELIGIBLE: Final = "ineligible"
SKIP_NO_USABLE_EMAIL: Final = "no_usable_email"
SKIP_INCOMPLETE_SEQUENCE: Final = "incomplete_sequence"

# Email step -> the follow-up number the calendar uses (step 1 is planned for the start time).
FOLLOW_UP_STEP_NUMBER: Final[dict[EmailStructureStep, int]] = {
    EmailStructureStep.FOLLOW_UP_1: 2,
    EmailStructureStep.FOLLOW_UP_2: 3,
}
# The step that has to be sent before each follow-up may go, and that its gap is counted from.
PREVIOUS_STEP: Final[dict[EmailStructureStep, EmailStructureStep]] = {
    EmailStructureStep.FOLLOW_UP_1: EmailStructureStep.FIRST_EMAIL,
    EmailStructureStep.FOLLOW_UP_2: EmailStructureStep.FOLLOW_UP_1,
}
SEQUENCE_STEPS: Final = (
    EmailStructureStep.FIRST_EMAIL,
    EmailStructureStep.FOLLOW_UP_1,
    EmailStructureStep.FOLLOW_UP_2,
)


class NoMailboxError(Exception):
    """The campaign has no usable mailbox: none set, none owned by the rep, or it is inactive."""


class AmbiguousMailboxError(Exception):
    """The rep owns more than one active mailbox and the campaign names none."""


@dataclass(frozen=True, slots=True)
class PlanResult:
    """What one planning run did.

    Attributes:
        planned_leads: Leads that have all three messages after the run (new or already there).
        created_messages: Rows inserted by this run (zero on a repeat run).
        skipped: Skipped leads per reason (SKIP_* codes).
    """

    planned_leads: int
    created_messages: int
    skipped: dict[str, int]


def resolve_campaign_mailbox(db: Session, campaign: Campaign) -> Mailbox:
    """The mailbox the campaign sends from (D-002, D-013).

    The campaign's own mailbox if set, otherwise the owner's single active mailbox.

    Raises:
        NoMailboxError: Nothing usable: the named mailbox is inactive or missing, or the owner
            has no active mailbox.
        AmbiguousMailboxError: The owner has several active mailboxes and none is named.
    """
    if campaign.mailbox_id is not None:
        named = db.get(Mailbox, campaign.mailbox_id)
        if named is None or not named.is_active:
            raise NoMailboxError
        return named
    owned = list(
        db.scalars(
            select(Mailbox)
            .where(Mailbox.owner_id == campaign.owner_id, Mailbox.is_active.is_(True))
            .order_by(Mailbox.created_at, Mailbox.id)
        )
    )
    if not owned:
        raise NoMailboxError
    if len(owned) > 1:
        raise AmbiguousMailboxError
    return owned[0]


def pick_address(emails: Sequence[PersonEmail]) -> PersonEmail | None:
    """The one work address to email, or None when there is no clear choice (decision 6).

    Usable means a work address not marked invalid (D-072, D-073). One usable primary address
    wins; with no primary, a single usable address wins; anything else is ambiguous.
    """
    usable = [e for e in emails if e.type == EmailType.WORK and not e.is_invalid]
    primary = [e for e in usable if e.is_primary]
    if len(primary) == 1:
        return primary[0]
    if not primary and len(usable) == 1:
        return usable[0]
    return None


def idempotency_key(draft_id: uuid.UUID) -> str:
    """The queue key of a draft's message: one message per draft, so a repeat run adds nothing."""
    return f"draft:{draft_id}"


def staggered_slot(
    earliest: datetime,
    previous: datetime | None,
    zone: ZoneInfo,
    window_start: time,
    window_end: time,
) -> datetime:
    """The planned time of the next message of a batch: one send gap after the previous one.

    Args:
        earliest: The first moment this message may go (warm-up end, or a follow-up's due time).
        previous: The planned time of the message before it in the same step, or None for the
            first one.
        zone: The recipient's zone, which decides the sending window.
        window_start: Local start of the sending window.
        window_end: Local end of the window (excluded).

    Returns:
        `max(earliest, previous + SEND_INTERVAL)`, moved to the next window start (Monday to
        Friday, D-083) when it falls outside the window, so the preview stays realistic.
    """
    candidate = earliest if previous is None else max(earliest, previous + SEND_INTERVAL)
    return next_send_slot(candidate, zone, window_start, window_end)


def sequential_follow_up_slot(
    db: Session,
    *,
    campaign_id: uuid.UUID,
    mailbox_id: uuid.UUID,
    earliest: datetime,
    previous: datetime | None,
    zone: ZoneInfo,
    exclude_message_ids: Collection[uuid.UUID] = (),
    limits: SendingLimits | None = None,
) -> datetime:
    """The planned time of a follow-up so it never overlaps another campaign on the same mailbox.

    The campaign's own batch is spaced one send gap apart as before (`staggered_slot`). On top of
    that, the slot moves past every busy block (mailbox_busy.busy_blocks) that other campaigns
    already hold on the mailbox that day, so two campaigns with follow-ups due the same day do not
    both start at the window start: the second begins when the first batch ends. A day that has no
    room left (its daily cap is reached, or the slot plus one email would end past the window) rolls
    to the next business day, again at its first free moment (D-082, D-083).

    Args:
        db: Open session (read only).
        campaign_id: The campaign being planned; its own rows are ignored (it spaces itself).
        mailbox_id: The mailbox that will send.
        earliest: The follow-up's due time before staggering.
        previous: Planned time of the campaign's previous message of the same step, if any.
        zone: The recipient's zone, which decides the sending window and the day.
        exclude_message_ids: Messages the caller is about to re-plan; their old times are ignored.
        limits: The campaign's effective settings; the global settings when None.

    Returns:
        A UTC instant at or after `staggered_slot(earliest, previous, ...)` that is free.
    """
    limits = limits or read_sending_limits(db)
    window_start = parse_window_time(limits.window_start)
    window_end = parse_window_time(limits.window_end)
    per_email = SEND_INTERVAL + GRAPH_SEND_OVERHEAD
    candidate = staggered_slot(earliest, previous, zone, window_start, window_end)
    for _ in range(MAX_FOLLOW_UP_DAYS_AHEAD):
        day = candidate.astimezone(zone).date()
        day_start = local_to_utc(day, time(0, 0), zone)
        next_day_start = local_to_utc(day + timedelta(days=1), time(0, 0), zone)
        window_end_utc = local_to_utc(day, window_end, zone)
        count, waiting = load_mailbox_day(
            db,
            mailbox_id,
            day_start,
            next_day_start,
            exclude_campaign_id=campaign_id,
            exclude_message_ids=exclude_message_ids,
        )
        if count >= limits.mailbox_daily_cap:
            candidate = staggered_slot(next_day_start, None, zone, window_start, window_end)
            continue
        busy_until = overlapping_block_end(
            busy_blocks(waiting, per_email), candidate, candidate + per_email
        )
        if busy_until is not None:
            candidate = staggered_slot(busy_until, None, zone, window_start, window_end)
            continue
        if candidate + per_email > window_end_utc:
            candidate = staggered_slot(next_day_start, None, zone, window_start, window_end)
            continue
        return candidate
    return candidate  # no free day within the horizon: keep the last (still valid) window slot


def follow_up_gap_days(limits: SendingLimits, step: EmailStructureStep) -> int:
    """Days to wait after the previous step before `step` (follow-up 1 or 2) is due (T-358).

    Reads the effective `sequence_day_gaps`: "0,3,7" gives 3 for follow-up 1 and 7 for follow-up 2.
    """
    gaps = parse_sequence_day_gaps(limits.sequence_day_gaps)
    return gaps[FOLLOW_UP_STEP_NUMBER[step] - 1]


def _earliest_planned_for(
    step: EmailStructureStep,
    basis: datetime,
    zone: ZoneInfo,
    window_start: time,
    limits: SendingLimits,
    not_before: datetime | None = None,
) -> datetime:
    """Earliest moment of a step before staggering.

    Step 1 is one warm-up after `basis`, but never before `not_before` (the rep's chosen start
    slot); a follow-up is `follow_up_gap_days` calendar days after `basis`, which is the previous
    step's planned time (weekend -> Mon, D-082).
    """
    if step is EmailStructureStep.FIRST_EMAIL:
        earliest = basis + FIRST_EMAIL_DELAY
        return earliest if not_before is None else max(earliest, not_before)
    return follow_up_due(basis, follow_up_gap_days(limits, step), zone, window_start)


def _mailbox_last_first_email(
    db: Session, mailbox: Mailbox, horizon_end: datetime
) -> datetime | None:
    """Latest planned or scheduled first-email time on the mailbox up to `horizon_end`, or None.

    The mailbox sends one email at a time, so a new campaign on it queues behind these. Like
    `throttle.next_gap_slot`, only slots within the scheduler's horizon count: a message planned
    for tomorrow does not delay one that can go now.
    """
    slot = func.coalesce(OutreachMessage.scheduled_for, OutreachMessage.planned_for)
    return db.scalar(
        select(func.max(slot))
        .select_from(OutreachMessage)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .where(
            OutreachMessage.mailbox_id == mailbox.id,
            OutreachMessage.status.in_(WAITING_STATUSES),
            EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
            slot <= horizon_end,
        )
    )


def _approved_leads(db: Session, campaign_id: uuid.UUID) -> list[tuple[EmailSequence, uuid.UUID]]:
    """Approved sequences of the campaign with their person ids, in a stable order."""
    rows = db.execute(
        select(EmailSequence, CampaignLead.person_id)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(
            CampaignLead.campaign_id == campaign_id,
            EmailSequence.status == SequenceStatus.APPROVED,
        )
        .order_by(CampaignLead.created_at, CampaignLead.id)
    )
    return [(sequence, person_id) for sequence, person_id in rows]


def count_approved_leads(db: Session, campaign_id: uuid.UUID) -> int:
    """How many leads of the campaign have an approved sequence (the first emails to queue)."""
    return len(_approved_leads(db, campaign_id))


def plan_messages(db: Session, campaign: Campaign, mailbox: Mailbox) -> PlanResult:
    """Create the missing `planned` messages of every approved sequence of the campaign.

    The caller owns the transaction (it locks the campaign first and commits after); this only
    adds rows and flushes. Running it twice creates nothing the second time.

    Args:
        db: Open session.
        campaign: The campaign being started.
        mailbox: The resolved sending mailbox (see resolve_campaign_mailbox).

    Returns:
        How many leads are planned, how many rows were created and which leads were skipped.
    """
    start = now()
    limits = get_effective_campaign_settings(db, campaign)
    window_start = parse_window_time(limits.window_start)
    window_end = parse_window_time(limits.window_end)
    default_zone = load_zone(read_default_timezone(db))
    context = build_context(db)

    leads = _approved_leads(db, campaign.id)
    sequence_ids = [sequence.id for sequence, _ in leads]
    drafts_by_sequence: dict[uuid.UUID, dict[EmailStructureStep, EmailDraft]] = {}
    for draft in db.scalars(select(EmailDraft).where(EmailDraft.sequence_id.in_(sequence_ids))):
        drafts_by_sequence.setdefault(draft.sequence_id, {})[draft.step] = draft
    existing_draft_ids = set(
        db.scalars(
            select(OutreachMessage.draft_id).where(OutreachMessage.campaign_id == campaign.id)
        )
    )
    people = {
        person.id: person
        for person in db.scalars(select(Person).where(Person.id.in_([pid for _, pid in leads])))
    }
    emails_by_person: dict[uuid.UUID, list[PersonEmail]] = {}
    for email in db.scalars(select(PersonEmail).where(PersonEmail.person_id.in_(list(people)))):
        emails_by_person.setdefault(email.person_id, []).append(email)

    # Last planned time per step: each new message queues one SEND_INTERVAL behind it, in lead
    # order (the scheduler's order). First emails also queue behind the mailbox's existing ones.
    last_slot: dict[EmailStructureStep, datetime] = {}
    mailbox_tail = _mailbox_last_first_email(db, mailbox, start + SLOT_HORIZON)
    if mailbox_tail is not None:
        last_slot[EmailStructureStep.FIRST_EMAIL] = mailbox_tail
    skipped: Counter[str] = Counter()
    planned_leads = 0
    created = 0
    for sequence, person_id in leads:
        drafts = drafts_by_sequence.get(sequence.id, {})
        person = people.get(person_id)
        if person is None or any(step not in drafts for step in SEQUENCE_STEPS):
            skipped[SKIP_INCOMPLETE_SEQUENCE] += 1
            continue
        if all(drafts[step].id in existing_draft_ids for step in SEQUENCE_STEPS):
            planned_leads += 1  # a repeat run: this lead is already fully planned
            continue
        verdict = check_eligibility(db, person, context)
        if not verdict.eligible:
            # "No usable address" is the one reason the rep can fix by editing the lead, so it
            # keeps its own code; every other blocking reason is counted as ineligible.
            reason = (
                SKIP_NO_USABLE_EMAIL
                if EligibilityReason.NO_USABLE_EMAIL in verdict.reasons
                else SKIP_INELIGIBLE
            )
            skipped[reason] += 1
            continue
        address = pick_address(emails_by_person.get(person.id, []))
        if address is None:
            skipped[SKIP_NO_USABLE_EMAIL] += 1
            continue
        zone = resolve_zone(person.timezone, person.country, default_zone).zone
        # Each follow-up counts from the previous step's planned time (the start when step 1
        # pre-exists), using the effective relative gaps.
        basis = start
        for step in SEQUENCE_STEPS:
            draft = drafts[step]
            if draft.id in existing_draft_ids:
                continue
            earliest = _earliest_planned_for(
                step, basis, zone, window_start, limits, not_before=campaign.scheduled_start_at
            )
            if step is EmailStructureStep.FIRST_EMAIL:
                slot = staggered_slot(earliest, last_slot.get(step), zone, window_start, window_end)
            else:
                # Follow-ups queue behind other campaigns' batches on the same mailbox.
                slot = sequential_follow_up_slot(
                    db,
                    campaign_id=campaign.id,
                    mailbox_id=mailbox.id,
                    earliest=earliest,
                    previous=last_slot.get(step),
                    zone=zone,
                    limits=limits,
                )
            last_slot[step] = slot
            basis = slot
            db.add(
                OutreachMessage(
                    draft_id=draft.id,
                    campaign_id=campaign.id,
                    person_id=person.id,
                    person_email_id=address.id,
                    mailbox_id=mailbox.id,
                    status=OutreachMessageStatus.PLANNED,
                    planned_for=slot,
                    idempotency_key=idempotency_key(draft.id),
                )
            )
            created += 1
        planned_leads += 1
    db.flush()
    return PlanResult(planned_leads=planned_leads, created_messages=created, skipped=dict(skipped))
