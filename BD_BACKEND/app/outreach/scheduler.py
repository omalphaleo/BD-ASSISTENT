"""The scheduler tick: decide which queued messages may go out now (M5-A5).

Needed because approved campaigns only become `planned` rows (planning.py); nothing turns a row
into a send slot, enforces the limits of D-082 and D-083, or records why a message waits. One tick
(run every minute by the periodic task in tasks.py) looks at the messages that are due and, in
priority order, either marks them `scheduled` for now (A7's send job picks them up) or `deferred`
with a reason and a wake-up time. It never sends, renders, cancels or writes contact history.

Rules (M5-A5 plan, decisions 1 to 8):
- Each tick decides from the current counts; no future slot is reserved (decision 1). A deferred
  message is looked at again only once its `next_retry_at` has passed.
- Follow-ups (steps 2 and 3) become ready only when the step before them is `sent`; their
  `planned_for` is first corrected from the previous step's real send time with `follow_up_due`
  and the campaign's effective `sequence_day_gaps` (decisions 2 and 2b, D-082, T-358). Every
  campaign is judged under its own effective settings (an approved override, else global).
  Held, cancelled, sent, sending and failed messages are never touched, and only
  messages of `running` campaigns are considered (pause holds the rest, D-015).
- Order: follow-ups before first emails, then the most overdue (`planned_for`), then oldest and id
  (D-082). At most MAX_MESSAGES_PER_TICK messages are judged per tick.
- One tick at a time: a PostgreSQL advisory lock serialises ticks (the caps are global), and the
  candidate rows are locked with SKIP LOCKED so a pause or the sender never blocks the tick.
- Mailbox Approval Gate (M7-B2, D8): in graph mode a message whose mailbox is not `approved` is
  left out of the candidates and not written to; it is judged again on the first tick after the
  mailbox is approved. The send-time recheck in sending.py is the second line of defence.
- Runtime guard (run_guard.py): a due message whose sending window has ended, or that fell behind
  into another campaign's booking on the mailbox, pauses its campaign instead of being deferred.
- Opt-outs, replies and other eligibility reasons are not decided here: the send-time recheck in
  A7 cancels such messages (D-011). The tick is idempotent: running it twice changes nothing.
"""

import logging
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, case, exists, func, or_, select, true
from sqlalchemy.orm import Session, aliased

from app.campaigns.models import Campaign, CampaignStatus, EmailDraft
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.core.clock_service import refresh_offset
from app.leads.models import Person
from app.mail.connection_contracts import graph_enabled
from app.outreach.calendar import follow_up_due, load_zone, parse_window_time, resolve_zone
from app.outreach.campaign_settings import effective_limits_by_campaign
from app.outreach.limits import enforce_limits
from app.outreach.models import (
    Mailbox,
    MailboxConnectionStatus,
    OutreachMessage,
    OutreachMessageStatus,
)
from app.outreach.planning import (
    FOLLOW_UP_STEP_NUMBER,
    PREVIOUS_STEP,
    follow_up_gap_days,
    sequential_follow_up_slot,
)
from app.outreach.run_guard import auto_pause, delay_cause
from app.outreach.settings import SendingLimits, read_default_timezone
from app.outreach.throttle import next_gap_slot

logger = logging.getLogger(__name__)

# Bounds one tick so it stays short; a bigger backlog continues on the next tick. Far above what
# the default caps (30 a day, 8 an hour) let through in a minute.
MAX_MESSAGES_PER_TICK: Final = 200
# Fixed key of the PostgreSQL advisory lock that lets only one tick run at a time ("M5A5").
SCHEDULER_LOCK_KEY: Final = 0x4D354135
# Waiting for a decision: new messages, and deferred ones whose wake-up time has passed.
PENDING_STATUSES: Final = (OutreachMessageStatus.PLANNED, OutreachMessageStatus.DEFERRED)


@dataclass(frozen=True, slots=True)
class TickResult:
    """What one tick did (counts only, never lead data).

    Attributes:
        ran: False when another tick held the lock and this one did nothing.
        considered: Messages judged against the limits.
        scheduled: Messages given a send slot for now.
        deferred: Messages held back, per defer reason.
        corrected_follow_ups: Follow-ups whose `planned_for` was recomputed from step 1's send.
        auto_paused: Campaigns the runtime guard paused.
    """

    ran: bool
    considered: int = 0
    scheduled: int = 0
    deferred: dict[str, int] = field(default_factory=dict)
    corrected_follow_ups: int = 0
    auto_paused: int = 0


def _sent_sibling(step: EmailStructureStep) -> ColumnElement[bool]:
    """EXISTS: the same sequence has a `sent` message for `step` (correlated to EmailDraft)."""
    other_draft = aliased(EmailDraft)
    other_message = aliased(OutreachMessage)
    return exists().where(
        other_draft.sequence_id == EmailDraft.sequence_id,
        other_draft.step == step,
        other_message.draft_id == other_draft.id,
        other_message.status == OutreachMessageStatus.SENT,
    )


def _zone_of(person: Person, default_zone: ZoneInfo) -> ZoneInfo:
    """The recipient's zone (own, derived from country, or the default)."""
    return resolve_zone(person.timezone, person.country, default_zone).zone


def _correct_follow_up_due_times(
    db: Session, limits_by_campaign: dict[uuid.UUID, SendingLimits], default_zone: ZoneInfo
) -> int:
    """Recompute `planned_for` of follow-ups whose previous step has been sent (decision 2).

    A4 gave steps 2 and 3 a provisional date from the campaign start. Once the step before a
    follow-up really went out (step 1 for step 2, step 2 for step 3), the due time is the window
    start `sequence_day_gaps` days after that send (rolling weekends forward to Monday, T-358).
    Each campaign's own effective settings supply the gaps and the window start. A row is written
    only when its value changes, so a repeat tick changes nothing.

    Returns:
        How many follow-ups were corrected.
    """
    previous_draft = aliased(EmailDraft)
    previous_message = aliased(OutreachMessage)
    follows_previous = or_(
        *(
            and_(EmailDraft.step == step, previous_draft.step == previous)
            for step, previous in PREVIOUS_STEP.items()
        )
    )
    rows = list(
        db.execute(
            select(OutreachMessage, EmailDraft.step, previous_message.sent_at)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .join(Campaign, Campaign.id == OutreachMessage.campaign_id)
            .join(
                previous_draft,
                and_(previous_draft.sequence_id == EmailDraft.sequence_id, follows_previous),
            )
            .join(previous_message, previous_message.draft_id == previous_draft.id)
            .where(
                Campaign.status == CampaignStatus.RUNNING,
                EmailDraft.step.in_(list(FOLLOW_UP_STEP_NUMBER)),
                OutreachMessage.status.in_(PENDING_STATUSES),
                previous_message.sent_at.is_not(None),
            )
            .with_for_update(of=OutreachMessage, skip_locked=True)
        )
    )
    people = _load_people(db, {message.person_id for message, _, _ in rows})
    dues = {
        message.id: follow_up_due(
            previous_sent_at,
            follow_up_gap_days(limits_by_campaign[message.campaign_id], step),
            _zone_of(people[message.person_id], default_zone),
            parse_window_time(limits_by_campaign[message.campaign_id].window_start),
        )
        for message, step, previous_sent_at in rows
    }
    # Earliest due first, then oldest: a stable order, so a repeat tick computes the same slots.
    ordered = sorted(rows, key=lambda row: (dues[row[0].id], row[0].created_at, row[0].id))
    # Rows not yet placed in this run keep their old time out of the busy check; placed rows are
    # flushed and so count as busy for the next one (other campaigns queue behind them).
    unplaced_ids = {message.id for message, _, _ in rows}
    previous_in_batch: dict[tuple[uuid.UUID, EmailStructureStep], datetime] = {}
    corrected = 0
    for message, step, _ in ordered:
        batch_key = (message.campaign_id, step)
        slot = sequential_follow_up_slot(
            db,
            campaign_id=message.campaign_id,
            mailbox_id=message.mailbox_id,
            earliest=dues[message.id],
            previous=previous_in_batch.get(batch_key),
            zone=_zone_of(people[message.person_id], default_zone),
            exclude_message_ids=unplaced_ids,
            limits=limits_by_campaign[message.campaign_id],
        )
        previous_in_batch[batch_key] = slot
        unplaced_ids.discard(message.id)
        if message.planned_for != slot:
            message.planned_for = slot
            corrected += 1
        db.flush()
    return corrected


def _load_people(db: Session, person_ids: set[uuid.UUID]) -> dict[uuid.UUID, Person]:
    """The people with these ids, by id."""
    return {
        person.id: person for person in db.scalars(select(Person).where(Person.id.in_(person_ids)))
    }


def _ready_candidates(db: Session, current: datetime) -> list[OutreachMessage]:
    """Locked, ordered messages that are due and ready to be judged (at most the tick batch).

    Ready means: its campaign is running, it is `planned` or a `deferred` row whose wake-up time
    has passed, its due time has come, and a follow-up's previous step is `sent` (decision 2b).
    Rows another transaction holds are skipped, not waited for.
    """
    previous_step_sent = or_(
        EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
        *(
            and_(EmailDraft.step == step, _sent_sibling(previous))
            for step, previous in PREVIOUS_STEP.items()
        ),
    )
    first_email_last = case((EmailDraft.step == EmailStructureStep.FIRST_EMAIL, 1), else_=0)
    # The approval gate applies only in graph mode; in mock mode every message stays a candidate.
    mailbox_approved = (
        exists().where(
            Mailbox.id == OutreachMessage.mailbox_id,
            Mailbox.connection_status == MailboxConnectionStatus.APPROVED,
        )
        if graph_enabled()
        else true()
    )
    statement = (
        select(OutreachMessage)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .join(Campaign, Campaign.id == OutreachMessage.campaign_id)
        .where(
            Campaign.status == CampaignStatus.RUNNING,
            mailbox_approved,
            or_(
                OutreachMessage.status == OutreachMessageStatus.PLANNED,
                and_(
                    OutreachMessage.status == OutreachMessageStatus.DEFERRED,
                    or_(
                        OutreachMessage.next_retry_at.is_(None),
                        OutreachMessage.next_retry_at <= current,
                    ),
                ),
            ),
            OutreachMessage.planned_for <= current,
            previous_step_sent,
        )
        .order_by(
            first_email_last,  # follow-ups first (D-082)
            OutreachMessage.planned_for,
            OutreachMessage.created_at,
            OutreachMessage.id,
        )
        .limit(MAX_MESSAGES_PER_TICK)
        .with_for_update(of=OutreachMessage, skip_locked=True)
    )
    return list(db.scalars(statement))


def scheduler_tick(db: Session) -> TickResult:
    """Run one scheduler pass and commit it; safe to call again at any time.

    Args:
        db: Open session; this function owns the transaction and commits (or rolls back when
            another tick is running).

    Returns:
        What the tick did. `ran` is False when another tick held the lock.
    """
    # The worker has its own process clock: copy the admin's saved test-clock offset first.
    refresh_offset(db)
    if not db.scalar(select(func.pg_try_advisory_xact_lock(SCHEDULER_LOCK_KEY))):
        db.rollback()
        return TickResult(ran=False)

    current = now()
    default_zone = load_zone(read_default_timezone(db))
    # Each running campaign is judged under its own effective settings (T-358): global, plus an
    # approved override. One query for all of them, with the global settings read once.
    running_ids = set(
        db.scalars(select(Campaign.id).where(Campaign.status == CampaignStatus.RUNNING))
    )
    limits_by_campaign = effective_limits_by_campaign(db, running_ids)
    corrected = _correct_follow_up_due_times(db, limits_by_campaign, default_zone)
    messages = _ready_candidates(db, current)
    people = _load_people(db, {message.person_id for message in messages})

    deferred: Counter[str] = Counter()
    scheduled = 0
    paused: set[uuid.UUID] = set()
    for message in messages:
        if message.campaign_id in paused:
            continue  # its rows were just put on hold
        person = people[message.person_id]
        limits = limits_by_campaign[message.campaign_id]
        zone = _zone_of(person, default_zone)
        cause = delay_cause(db, message, message.planned_for, zone, limits, current)
        if cause is not None:
            # A campaign locked by someone else is left alone and judged again next tick.
            if auto_pause(db, message.campaign_id, cause, limits, skip_locked=True):
                paused.add(message.campaign_id)
                db.flush()
            continue
        verdict = enforce_limits(
            db,
            message,
            person,
            limits_by_campaign[message.campaign_id],
            default_zone,
            _zone_of(person, default_zone),
            current,
        )
        if verdict.allowed:
            # The 25-30 s send gap (throttle.py): a message whose slot is too far ahead is left
            # untouched and judged again next tick, so a pause still catches it unscheduled.
            slot = next_gap_slot(db, message.mailbox_id, current)
            if slot is None:
                continue
            message.status = OutreachMessageStatus.SCHEDULED
            message.scheduled_for = slot
            message.defer_reason = None
            message.next_retry_at = None
            scheduled += 1
        else:
            message.status = OutreachMessageStatus.DEFERRED
            message.defer_reason = str(verdict.reason)
            message.next_retry_at = verdict.retry_at
            deferred[str(verdict.reason)] += 1
        # Flushed one by one so the next message's counts include this decision.
        db.flush()
    db.commit()
    logger.info(
        "scheduler tick: considered=%d scheduled=%d deferred=%s corrected_follow_ups=%d "
        "auto_paused=%d",
        len(messages),
        scheduled,
        dict(deferred),
        corrected,
        len(paused),
    )
    return TickResult(
        ran=True,
        considered=len(messages),
        scheduled=scheduled,
        deferred=dict(deferred),
        corrected_follow_ups=corrected,
        auto_paused=len(paused),
    )
