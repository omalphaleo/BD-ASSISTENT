"""Send limits: the window, the minimum gap and every cap, checked for one message (M5-A5).

Needed because the scheduler (scheduler.py) may only give a message a send slot when the sending
window and all limits of D-082 and D-083 allow it, and must say why not otherwise. `enforce_limits`
answers that for one message: it returns the first failing `DeferReason` and the earliest time the
message could pass, or "allowed". The scheduler calls it, and the send pipeline (sending.py)
calls it again at send time.

Rules (M5-A5 plan, decisions 3 to 7):
- Check order, first failure wins: outside_window, min_gap, contact_limit, company_cap, daily_cap,
  hourly_cap. Person and clock reasons come first because they would still block a message when
  capacity is free.
- Capacity counts the mailbox's (or the company's) `scheduled`, `sending` and `sent` messages, at
  `sent_at` when known, else at `scheduled_for`. Planned, deferred, held, cancelled and failed
  messages never went out, so they do not count.
- A "day" for the daily and company caps is the calendar day in `sending.default_timezone`; the
  hourly cap is a rolling 60 minutes. The company cap counts distinct people across every mailbox
  and campaign, and a person already counted that day passes. Records with the same name at the
  same company count as one person (T-354), so two work emails of one person use one slot.
- The contact limit is not re-implemented: it is the CONTACT_LIMIT reason of `check_eligibility`
  with the admin's limit. Every other eligibility reason (opt-out, reply, cooling-off, ...) is
  ignored here and decided by the send-time recheck in A7.
- Local time is converted only through `calendar.py`; the clock is passed in, never read here.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, select, true
from sqlalchemy.orm import Session

from app.compliance.contracts import EligibilityContext, EligibilityReason
from app.compliance.eligibility import check_eligibility
from app.leads.matching import person_identity_key
from app.leads.models import Person, Touch, TouchChannel, TouchDirection
from app.outreach.calendar import (
    add_business_days,
    local_to_utc,
    next_send_slot,
    parse_window_time,
)
from app.outreach.contracts import DeferReason
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.settings import SendingLimits

# Messages that count toward a cap: they went out or are about to (decision 3).
COUNTED_STATUSES: Final = (
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.SENDING,
    OutreachMessageStatus.SENT,
)
ROLLING_HOUR: Final = timedelta(hours=1)
MIDNIGHT: Final = time(0, 0)


@dataclass(frozen=True, slots=True)
class LimitVerdict:
    """The answer of `enforce_limits`.

    Attributes:
        reason: The first limit that blocks the message, or None when it may go now.
        retry_at: Earliest UTC time the message could pass, or None when it may go now. It is a
            wake-up time, not a reservation: the scheduler checks again then.
    """

    reason: DeferReason | None
    retry_at: datetime | None

    @property
    def allowed(self) -> bool:
        """True when no limit blocks the message."""
        return self.reason is None


ALLOWED: Final = LimitVerdict(reason=None, retry_at=None)


def _slot_time() -> ColumnElement[datetime]:
    """When a counted message occupies capacity: its real send time, else its slot."""
    return func.coalesce(OutreachMessage.sent_at, OutreachMessage.scheduled_for)


def _day_bounds(current: datetime, default_zone: ZoneInfo) -> tuple[datetime, datetime]:
    """UTC start and end of the default-zone calendar day that contains `current`."""
    day = current.astimezone(default_zone).date()
    return (
        local_to_utc(day, MIDNIGHT, default_zone),
        local_to_utc(day + timedelta(days=1), MIDNIGHT, default_zone),
    )


def _not_excluded(exclude_message_id: uuid.UUID | None) -> ColumnElement[bool]:
    """Condition that leaves out the message being judged, so it never counts against itself."""
    if exclude_message_id is None:
        return true()
    return OutreachMessage.id != exclude_message_id


def _counted_times(
    db: Session,
    exclude_message_id: uuid.UUID | None,
    *conditions: ColumnElement[bool],
) -> list[datetime]:
    """Occupancy times of the counted messages that match the conditions, oldest first."""
    return list(
        db.scalars(
            select(_slot_time())
            .where(
                OutreachMessage.status.in_(COUNTED_STATUSES),
                _not_excluded(exclude_message_id),
                *conditions,
            )
            .order_by(_slot_time())
        )
    )


def _min_gap_verdict(
    db: Session,
    person: Person,
    limits: SendingLimits,
    zone: ZoneInfo,
    current: datetime,
    window_start: time,
) -> LimitVerdict:
    """Defer while fewer than `min_gap_business_days` business days passed since the last email."""
    last_touch = db.scalar(
        select(func.max(Touch.occurred_at)).where(
            Touch.person_id == person.id,
            Touch.channel == TouchChannel.EMAIL,
            Touch.direction == TouchDirection.OUTBOUND,
        )
    )
    if last_touch is None:
        return ALLOWED
    allowed_day = add_business_days(
        last_touch.astimezone(zone).date(), limits.min_gap_business_days
    )
    if current.astimezone(zone).date() >= allowed_day:
        return ALLOWED
    return LimitVerdict(DeferReason.MIN_GAP, local_to_utc(allowed_day, window_start, zone))


def _contact_limit_verdict(
    db: Session,
    person: Person,
    limits: SendingLimits,
    zone: ZoneInfo,
    current: datetime,
    window_start: time,
) -> LimitVerdict:
    """Defer when the person already has the maximum emails in the 30-day window (D-083).

    Uses the one eligibility service with the admin's limit; only its CONTACT_LIMIT reason is
    read here (decision 5). The message is looked at again at the next business day's window
    start, because the oldest counted email leaves the window with the passing days.
    """
    context = EligibilityContext(
        now=current,
        cooling_off_days=limits.cooling_off_days,
        contact_limit=limits.person_contact_limit,
    )
    if EligibilityReason.CONTACT_LIMIT not in check_eligibility(db, person, context).reasons:
        return ALLOWED
    next_day = add_business_days(current.astimezone(zone).date(), 1)
    return LimitVerdict(DeferReason.CONTACT_LIMIT, local_to_utc(next_day, window_start, zone))


def _company_cap_verdict(
    db: Session,
    person: Person,
    limits: SendingLimits,
    default_zone: ZoneInfo,
    zone: ZoneInfo,
    current: datetime,
    window: tuple[time, time],
    exclude_message_id: uuid.UUID | None,
) -> LimitVerdict:
    """Defer when `company_daily_cap` other people of the company were contacted today.

    A person already counted today passes (a follow-up to someone contacted today adds nobody),
    and a lead with no company has no company cap.
    """
    if person.company_id is None:
        return ALLOWED
    day_start, day_end = _day_bounds(current, default_zone)
    # Same name at the same company counts as one person, even with two work emails (T-354), so
    # the cap is counted on identity keys and not on person ids.
    contacted_today: set[str] = {
        person_identity_key(first_name, last_name, person_id)
        for person_id, first_name, last_name in db.execute(
            select(Person.id, Person.first_name, Person.last_name)
            .join(OutreachMessage, OutreachMessage.person_id == Person.id)
            .where(
                Person.company_id == person.company_id,
                OutreachMessage.status.in_(COUNTED_STATUSES),
                _not_excluded(exclude_message_id),
                _slot_time() >= day_start,
                _slot_time() < day_end,
            )
            .distinct()
        )
    }
    own_key = person_identity_key(person.first_name, person.last_name, person.id)
    if own_key in contacted_today or len(contacted_today) < limits.company_daily_cap:
        return ALLOWED
    return LimitVerdict(DeferReason.COMPANY_CAP, next_send_slot(day_end, zone, *window))


def _daily_cap_verdict(
    db: Session,
    message: OutreachMessage,
    limits: SendingLimits,
    default_zone: ZoneInfo,
    zone: ZoneInfo,
    current: datetime,
    window: tuple[time, time],
    exclude_message_id: uuid.UUID | None,
) -> LimitVerdict:
    """Defer when the mailbox already sent or holds `mailbox_daily_cap` emails today."""
    day_start, day_end = _day_bounds(current, default_zone)
    today = _counted_times(
        db,
        exclude_message_id,
        OutreachMessage.mailbox_id == message.mailbox_id,
        _slot_time() >= day_start,
        _slot_time() < day_end,
    )
    if len(today) < limits.mailbox_daily_cap:
        return ALLOWED
    return LimitVerdict(DeferReason.DAILY_CAP, next_send_slot(day_end, zone, *window))


def _hourly_cap_verdict(
    db: Session,
    message: OutreachMessage,
    limits: SendingLimits,
    current: datetime,
    exclude_message_id: uuid.UUID | None,
) -> LimitVerdict:
    """Defer when the mailbox has `mailbox_hourly_cap` emails inside the last 60 minutes.

    The wake-up is when enough of the oldest counted emails have left the rolling hour for one
    more to fit (decision 3, rolling hour).
    """
    recent = _counted_times(
        db,
        exclude_message_id,
        OutreachMessage.mailbox_id == message.mailbox_id,
        _slot_time() > current - ROLLING_HOUR,
    )
    if len(recent) < limits.mailbox_hourly_cap:
        return ALLOWED
    leaves_window = recent[len(recent) - limits.mailbox_hourly_cap]
    return LimitVerdict(DeferReason.HOURLY_CAP, leaves_window + ROLLING_HOUR)


def enforce_limits(
    db: Session,
    message: OutreachMessage,
    person: Person,
    limits: SendingLimits,
    default_zone: ZoneInfo,
    zone: ZoneInfo,
    current: datetime,
    *,
    exclude_message_id: uuid.UUID | None = None,
) -> LimitVerdict:
    """Check one message against the window and every limit; the first failure wins.

    Args:
        db: Open session (read-only here).
        message: The queued message being judged (it does not count against itself).
        person: The message's recipient.
        limits: The effective sending limits.
        default_zone: The `sending.default_timezone` zone that defines a "day" for the caps.
        zone: The recipient's zone, which defines the sending window and business days.
        current: The moment being judged (from `core.clock.now()`, passed in by the caller).
        exclude_message_id: A queue row that must not count toward the caps. The send-time
            recheck passes the row it is about to send, which is already `scheduled` or `sending`
            and would otherwise count against itself (M5-A7 decision 2); the scheduler passes
            nothing, because its rows are `planned` or `deferred`, which are never counted.

    Returns:
        `ALLOWED`, or the first failing reason with the earliest time it could pass.
    """
    window_start = parse_window_time(limits.window_start)
    window_end = parse_window_time(limits.window_end)
    slot = next_send_slot(current, zone, window_start, window_end)
    if slot != current:
        return LimitVerdict(DeferReason.OUTSIDE_WINDOW, slot)
    window = (window_start, window_end)
    verdict = _min_gap_verdict(db, person, limits, zone, current, window_start)
    if not verdict.allowed:
        return verdict
    verdict = _contact_limit_verdict(db, person, limits, zone, current, window_start)
    if not verdict.allowed:
        return verdict
    verdict = _company_cap_verdict(
        db, person, limits, default_zone, zone, current, window, exclude_message_id
    )
    if not verdict.allowed:
        return verdict
    verdict = _daily_cap_verdict(
        db, message, limits, default_zone, zone, current, window, exclude_message_id
    )
    if not verdict.allowed:
        return verdict
    return _hourly_cap_verdict(db, message, limits, current, exclude_message_id)
