"""Reply follow-up deadline (SLA) and the hourly reminders until a rep handles the reply.

Needed because an unanswered reply must not be forgotten: every actionable reply gets a
same-business-day deadline (D-032) and the campaign owner is reminded hourly, inside business
hours, until the reply is marked handled (D-105). start_sla() opens the clock from the notify job
(reply_tasks.py); sla_sweep() is run hourly by sla_tasks.py. The module never imports `mail`
actions: "handled" is read from reply_classifications, the one place A's mark-handled writes.

Rules (M6-B3 plan, decisions 1 to 8):
- Due: end of the same business day when the reply arrives before close of business on a
  business day, otherwise end of the next business day. Zone: the global default zone.
- Out-of-office starts no clock; an unhandled reply with no clock gets one from the sweep
  (safety net, replies of the last 30 days only).
- Reminders go to the campaign owner (lead owner when the owner is inactive), only on business
  days between the sending window start and close of business, at most one per interval; the
  first reminder of a reply is also emailed.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.core.clock import now
from app.core.models import User
from app.leads.models import Person
from app.mail.models import InboundMessage, MailThread, ReplyClassification
from app.notifications.email_delivery import NotificationMailer, email_notification
from app.notifications.models import NotificationType, SlaReminder
from app.notifications.reply_alerts import QUIET_CATEGORIES
from app.notifications.services import notify
from app.outreach.calendar import (
    add_business_days,
    is_business_day,
    load_zone,
    local_to_utc,
    parse_window_time,
)
from app.outreach.settings import (
    _rows_by_key,
    read_default_timezone,
    read_sending_limits,
)

logger = logging.getLogger(__name__)

# Setting rows (names agreed in milestone/M6.md section 4). B5 adds the admin screen that writes
# them; until a row exists, or when it holds something unusable, the code default applies.
SLA_CLOSE_KEY: Final = "replies.sla_business_hours_end"
SLA_INTERVAL_KEY: Final = "replies.sla_reminder_interval_minutes"
DEFAULT_SLA_CLOSE: Final = "17:00"
DEFAULT_SLA_INTERVAL_MINUTES: Final = 60
# The sweep runs hourly, so a shorter interval could never be honoured; a day is the longest
# gap that still counts as a reminder.
MIN_SLA_INTERVAL_MINUTES: Final = 60
MAX_SLA_INTERVAL_MINUTES: Final = 24 * 60

# Hourly cron jobs start a few seconds apart, so "exactly one interval ago" would skip a whole
# hour. A reminder is due when the last one is at least interval minus this slack old.
GAP_TOLERANCE: Final = timedelta(minutes=5)
# Rows handled per sweep (oldest due first); a backlog drains over the next runs.
SWEEP_BATCH_SIZE: Final = 500
# The safety net only opens clocks for recent replies, so an old unhandled reply found after an
# outage does not suddenly start nagging.
SAFETY_NET_DAYS: Final = 30


@dataclass(frozen=True, slots=True)
class SlaSettings:
    """The effective close of business (local time) and the gap between reminders."""

    close: time
    interval: timedelta


@dataclass(frozen=True, slots=True)
class SweepResult:
    """What one sweep did, as counts only (never lead data)."""

    opened: int = 0
    closed: int = 0
    reminded: int = 0
    emailed: int = 0


def _usable_close(stored: object) -> time | None:
    """The stored close of business when it is a valid "HH:MM" text, else None."""
    if not isinstance(stored, str):
        return None
    try:
        return parse_window_time(stored)
    except ValueError:
        return None


def _usable_interval(stored: object) -> int | None:
    """The stored interval in minutes when it is a whole number in range, else None."""
    if isinstance(stored, bool) or not isinstance(stored, int):
        return None
    if MIN_SLA_INTERVAL_MINUTES <= stored <= MAX_SLA_INTERVAL_MINUTES:
        return stored
    return None


def read_sla_settings(db: Session) -> SlaSettings:
    """Return the effective SLA settings; a missing or unusable row reads as the default.

    No permission check: the notify job and the sweep call this. A bad edit can never stop
    the reminders.
    """
    rows = _rows_by_key(db, [SLA_CLOSE_KEY, SLA_INTERVAL_KEY])
    close_row, interval_row = rows.get(SLA_CLOSE_KEY), rows.get(SLA_INTERVAL_KEY)
    close = _usable_close(close_row.value) if close_row is not None else None
    interval = _usable_interval(interval_row.value) if interval_row is not None else None
    return SlaSettings(
        close=close or parse_window_time(DEFAULT_SLA_CLOSE),
        interval=timedelta(minutes=interval or DEFAULT_SLA_INTERVAL_MINUTES),
    )


def compute_due_at(received_at: datetime, zone: ZoneInfo, close: time) -> datetime:
    """When the follow-up is due, in UTC (M6 decision 3).

    A reply that arrives on a business day before close of business is due at that day's close.
    A later or weekend reply is due at close of the next business day. No holiday calendar
    (D-083).

    Args:
        received_at: When the reply arrived (timezone-aware).
        zone: The zone whose business days and close of business apply.
        close: Local close of business.

    Returns:
        The deadline as a UTC instant.
    """
    local = received_at.astimezone(zone)
    day = local.date()
    if not (is_business_day(day) and local.time() < close):
        day = add_business_days(day, 1)
    return local_to_utc(day, close, zone)


def in_reminder_window(moment: datetime, zone: ZoneInfo, start: time, close: time) -> bool:
    """True on a business day from `start` (included) to `close` (excluded), in `zone`."""
    local = moment.astimezone(zone)
    return is_business_day(local.date()) and start <= local.time() < close


def _reminder_window_start(window_start: str, close: time) -> time:
    """The sending window start, or midnight when it does not come before close of business.

    A misconfigured pair must not silence every reminder, so reminders then run until close.
    """
    start = parse_window_time(window_start)
    return start if start < close else time.min


def _active_user_id(db: Session, *candidates: uuid.UUID | None) -> uuid.UUID | None:
    """The first candidate that is an active user (decision 4: owner, then lead owner)."""
    for user_id in candidates:
        if user_id is None:
            continue
        user = db.get(User, user_id)
        if user is not None and user.is_active:
            return user.id
    return None


def _campaign_and_person_id(
    db: Session, inbound: InboundMessage
) -> tuple[Campaign, uuid.UUID] | None:
    """The campaign and lead of the reply's thread, or None when either is gone."""
    thread = db.get(MailThread, inbound.thread_id)
    campaign = db.get(Campaign, thread.campaign_id) if thread else None
    if thread is None or campaign is None:
        return None
    return campaign, thread.person_id


def start_sla(db: Session, inbound_message_id: uuid.UUID) -> bool:
    """Open the follow-up clock of one reply (idempotent; never commits).

    Does nothing when the reply or its classification is missing (for example after
    erase-person, D-099), for out-of-office (M6 decision 4), for a reply already handled, or
    when no active owner can be reminded. The unique key on the reply makes a retry or a race a
    no-op.

    Args:
        db: Open session; the caller owns the transaction and commits.
        inbound_message_id: The stored reply.

    Returns:
        True when a new clock was created.
    """
    inbound = db.get(InboundMessage, inbound_message_id)
    classification = db.scalar(
        select(ReplyClassification).where(
            ReplyClassification.inbound_message_id == inbound_message_id
        )
    )
    if inbound is None or classification is None:
        return False
    if classification.category in QUIET_CATEGORIES or classification.handled_at is not None:
        return False
    context = _campaign_and_person_id(db, inbound)
    if context is None:
        return False
    campaign, person_id = context
    lead_owner_id = db.scalar(select(Person.owner_id).where(Person.id == person_id))
    user_id = _active_user_id(db, campaign.owner_id, lead_owner_id)
    if user_id is None:
        return False

    settings = read_sla_settings(db)
    zone = load_zone(read_default_timezone(db))
    due_at = compute_due_at(inbound.received_at, zone, settings.close)
    # ON CONFLICT DO NOTHING: two jobs for one reply cannot both create the row.
    inserted = db.execute(
        insert(SlaReminder)
        .values(inbound_message_id=inbound_message_id, user_id=user_id, due_at=due_at)
        .on_conflict_do_nothing(constraint="uq_sla_reminders_inbound_message_id")
        .returning(SlaReminder.id)
    ).scalar_one_or_none()
    return inserted is not None


def _open_missing_clocks(db: Session, current: datetime) -> int:
    """Safety net (decision 1): start a clock for recent actionable replies that have none."""
    missing = db.scalars(
        select(ReplyClassification.inbound_message_id)
        .join(InboundMessage, InboundMessage.id == ReplyClassification.inbound_message_id)
        .outerjoin(SlaReminder, SlaReminder.inbound_message_id == InboundMessage.id)
        .where(
            SlaReminder.id.is_(None),
            ReplyClassification.handled_at.is_(None),
            ReplyClassification.category.not_in(QUIET_CATEGORIES),
            InboundMessage.received_at >= current - timedelta(days=SAFETY_NET_DAYS),
        )
        .order_by(InboundMessage.received_at)
        .limit(SWEEP_BATCH_SIZE)
    ).all()
    return sum(start_sla(db, inbound_id) for inbound_id in missing)


def _close_handled_clocks(db: Session) -> int:
    """Copy `handled_at` of the classification onto open clocks so they leave the open index.

    Decision 5: the classification is the only truth; this copy keeps the hourly scan small.
    """
    result = db.execute(
        update(SlaReminder)
        .where(
            SlaReminder.handled_at.is_(None),
            SlaReminder.inbound_message_id == ReplyClassification.inbound_message_id,
            ReplyClassification.handled_at.is_not(None),
        )
        .values(handled_at=ReplyClassification.handled_at)
    )
    return result.rowcount or 0


def _reminder_title(campaign_name: str) -> str:
    """Bell text: the campaign name only, never lead data or reply text."""
    return f"Reply still waiting for follow-up in campaign {campaign_name}"


def _remind_one(
    db: Session,
    reminder_id: uuid.UUID,
    current: datetime,
    gap_cutoff: datetime,
    mailer: NotificationMailer | None,
) -> tuple[bool, bool]:
    """Send one reminder if the row is still due after locking it; commit the result.

    Returns:
        (reminded, emailed). A row another worker holds, or one that stopped being due while
        waiting, returns (False, False).
    """
    # Re-check every condition under the lock: the row may have been handled or reminded by
    # another run since the candidate list was read (decision 8).
    reminder = db.scalar(
        select(SlaReminder)
        .where(
            SlaReminder.id == reminder_id,
            SlaReminder.handled_at.is_(None),
            SlaReminder.due_at <= current,
            (SlaReminder.last_reminded_at.is_(None)) | (SlaReminder.last_reminded_at <= gap_cutoff),
        )
        .with_for_update(skip_locked=True)
    )
    if reminder is None:
        db.rollback()
        return False, False
    classification = db.scalar(
        select(ReplyClassification).where(
            ReplyClassification.inbound_message_id == reminder.inbound_message_id
        )
    )
    inbound = db.get(InboundMessage, reminder.inbound_message_id)
    context = _campaign_and_person_id(db, inbound) if inbound is not None else None
    if classification is None or context is None:
        db.rollback()
        return False, False
    if classification.handled_at is not None or classification.category in QUIET_CATEGORIES:
        # Handled meanwhile, or relabelled out-of-office: the reply no longer needs a follow-up.
        reminder.handled_at = classification.handled_at or current
        db.commit()
        return False, False
    user = db.get(User, reminder.user_id)
    if user is None or not user.is_active:
        db.rollback()
        return False, False

    campaign, _ = context
    notification = notify(
        db,
        user_id=reminder.user_id,
        type=NotificationType.SLA_REMINDER,
        title=_reminder_title(campaign.name),
        link=f"/replies/{reminder.inbound_message_id}",
        campaign_id=campaign.id,
        inbound_message_id=reminder.inbound_message_id,
    )
    reminder.last_reminded_at = current
    reminder.reminder_count += 1
    first = reminder.reminder_count == 1
    db.commit()
    if not first:
        return True, False
    # Decision 6: only the first reminder is emailed, after the alert is saved, in its own
    # transaction so a mail problem never removes the in-app alert.
    emailed = email_notification(db, notification, mailer)
    db.commit()
    return True, emailed


def sla_sweep(db: Session, mailer: NotificationMailer | None = None) -> SweepResult:
    """Run one hourly pass: open missing clocks, close handled ones, send the due reminders.

    Commits itself, one reminder at a time, so a failure loses at most the row in hand and a
    rerun sends nothing twice (the gap check). Outside business hours it only does the
    bookkeeping and sends nothing (decision 7).

    Args:
        db: Open session.
        mailer: Where the first-reminder email goes; the configured mailer when omitted.

    Returns:
        Counts of clocks opened and closed, reminders sent and emails handed over.
    """
    current = now()
    opened = _open_missing_clocks(db, current)
    closed = _close_handled_clocks(db)
    db.commit()

    settings = read_sla_settings(db)
    zone = load_zone(read_default_timezone(db))
    start = _reminder_window_start(read_sending_limits(db).window_start, settings.close)
    if not in_reminder_window(current, zone, start, settings.close):
        return SweepResult(opened=opened, closed=closed)

    gap_cutoff = current - settings.interval + GAP_TOLERANCE
    candidates = db.scalars(
        select(SlaReminder.id)
        .where(
            SlaReminder.handled_at.is_(None),
            SlaReminder.due_at <= current,
            (SlaReminder.last_reminded_at.is_(None)) | (SlaReminder.last_reminded_at <= gap_cutoff),
        )
        .order_by(SlaReminder.due_at)
        .limit(SWEEP_BATCH_SIZE)
    ).all()
    db.commit()  # end the read transaction before the per-row locks

    reminded = emailed = 0
    for reminder_id in candidates:
        was_reminded, was_emailed = _remind_one(db, reminder_id, current, gap_cutoff, mailer)
        reminded += was_reminded
        emailed += was_emailed
    return SweepResult(opened=opened, closed=closed, reminded=reminded, emailed=emailed)
