"""The 15-minute start slots a rep may pick for Start or Resume, and their server-side check.

Needed so a campaign can begin at a chosen time inside the admin's sending window without ever
risking to spill past the window's end: the slot list is the only place that knows the window,
the caps, the send pace and the safety buffer, so the frontend just renders it and the start and
resume services validate the same list before accepting a time (no rule lives in the browser).

Rules:
- The window (start, end) and the daily and hourly caps come from the settings store through
  `read_sending_limits`; the zone is the requested one or the default zone setting. Nothing here
  names a clock time. Sending days are Monday to Friday (D-083); there is no setting for them.
- Slots are the :00, :15, :30 and :45 marks of the local clock inside [window_start, window_end).
- One email takes `SEND_INTERVAL` (the send gap, throttle.py) plus `GRAPH_SEND_OVERHEAD`
  (Microsoft Graph latency allowance). The campaign's own send time covers only its new leads;
  the hourly cap adds waiting time when that batch exceeds it. Emails already queued on the
  mailbox are NOT added to it: they are time-aware, so a 09:00 follow-up never shortens the
  afternoon slots.
- A slot is offered only when slot + campaign send time + `SAFETY_BUFFER` fits before the window
  end, it is not in the past (core.clock.now()), the daily cap still has room for the batch
  (D-083), the campaign's send span does not overlap any continuous busy block the mailbox's
  waiting emails form that day (mailbox_busy.py; a batch running 09:00-09:40 is one block, pacing
  gap included), and every block at or after the slot still ends inside the window.
"""

import math
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.clock import now
from app.outreach.calendar import (
    add_business_days,
    is_business_day,
    load_zone,
    local_to_utc,
    parse_window_time,
)
from app.outreach.mailbox_busy import (
    BusyBlock,
    busy_blocks,
    load_mailbox_day,
    overlapping_block_end,
)
from app.outreach.schemas import AvailableSlotsResponse, StartSlot
from app.outreach.settings import SendingLimits, read_default_timezone, read_sending_limits
from app.outreach.throttle import GRAPH_SEND_OVERHEAD, SEND_INTERVAL

SLOT_MINUTES: Final = 15
# The minimum time kept free at the end of the window for Graph latency and retries.
SAFETY_BUFFER: Final = timedelta(hours=1)
SECONDS_PER_HOUR: Final = 3600
MINUTES_PER_HOUR: Final = 60


class InvalidStartSlotError(Exception):
    """The requested start time is not one of the currently available 15-minute slots."""


def _minutes(moment: time) -> int:
    """Minutes since midnight of a wall-clock time."""
    return moment.hour * MINUTES_PER_HOUR + moment.minute


def _candidate_times(window_start: time, window_end: time) -> list[time]:
    """The quarter-hour marks of the local clock in [window_start, window_end)."""
    first = math.ceil(_minutes(window_start) / SLOT_MINUTES) * SLOT_MINUTES
    return [
        time(minute // MINUTES_PER_HOUR, minute % MINUTES_PER_HOUR)
        for minute in range(first, _minutes(window_end), SLOT_MINUTES)
    ]


def _is_free_on_mailbox(
    start_at: datetime,
    send_time: timedelta,
    blocks: list[BusyBlock],
    window_end_utc: datetime,
) -> bool:
    """True when the campaign can send from `start_at` without colliding with a busy block.

    `blocks` are the mailbox's continuous busy intervals that day (mailbox_busy.busy_blocks): a
    batch of follow-ups running 09:00-09:40 is one block, so no slot inside it (or whose span
    reaches into it) is offered. The campaign occupies [start_at, start_at + send_time); any
    overlap would send from the same mailbox at once or break the pacing gap. A block that starts
    after the campaign must still end before the window closes.
    """
    if overlapping_block_end(blocks, start_at, start_at + send_time) is not None:
        return False
    return all(
        block_end <= window_end_utc for block_start, block_end in blocks if block_start >= start_at
    )


def _send_duration(emails: int, hourly_cap: int) -> timedelta:
    """Time to send `emails` one after another: the pace, or the hourly cap when that is slower.

    Over the hourly cap the mailbox waits for the next hour, so the cap bounds the pace.
    """
    pace = emails * (SEND_INTERVAL + GRAPH_SEND_OVERHEAD)
    full_hours_waiting = max(emails - 1, 0) // hourly_cap
    capped = timedelta(hours=full_hours_waiting) + min(emails, hourly_cap) * (
        SEND_INTERVAL + GRAPH_SEND_OVERHEAD
    )
    return max(pace, capped)


def _minutes_of(duration: timedelta) -> int:
    """Whole minutes, rounded up, so a displayed requirement is never understated."""
    return math.ceil(duration.total_seconds() / SECONDS_PER_HOUR * MINUTES_PER_HOUR)


def _empty_reason(
    *,
    target_date: date,
    today: date,
    emails: int,
    remaining_daily: int,
    daily_cap: int,
    window_left: timedelta,
    required: timedelta,
    send_time: timedelta,
    window_text: str,
    blocked_by_queue: bool,
) -> str:
    """Why no slot fits on `target_date` (first matching reason), with the numbers."""
    if not is_business_day(target_date):
        return f"{target_date} is not a sending day (Monday to Friday)."
    if target_date < today:
        return f"{target_date} is in the past."
    if emails > remaining_daily:
        return (
            f"The mailbox's daily cap ({daily_cap}) leaves room for {max(remaining_daily, 0)} "
            f"more emails on {target_date}, but this campaign needs {emails}."
        )
    if blocked_by_queue:
        return (
            "Every start time that fits the window overlaps emails already queued on this "
            f"mailbox on {target_date}."
        )
    return (
        f"This campaign needs {_minutes_of(required)} min ({_minutes_of(send_time)} min to send "
        f"+ {_minutes_of(SAFETY_BUFFER)} min safety buffer) but only "
        f"{max(_minutes_of(window_left), 0)} min of the sending window ({window_text}) remain on "
        f"{target_date}."
    )


def get_available_start_slots(
    db: Session,
    *,
    mailbox_id: uuid.UUID,
    eligible_lead_count: int,
    target_date: date,
    zone: ZoneInfo | None = None,
    limits: SendingLimits | None = None,
) -> AvailableSlotsResponse:
    """The 15-minute start slots on `target_date` that can finish inside the sending window.

    Args:
        db: Open session (read only).
        mailbox_id: The mailbox that will send; its emails already queued that day count.
        eligible_lead_count: First emails the campaign will queue (one per lead).
        target_date: The local calendar day in `zone`.
        zone: The sending zone; the default zone setting when None.
        limits: The campaign's effective settings (get_effective_campaign_settings, so an
            approved override applies); the global settings when None.

    Returns:
        The slots (possibly none), the window, the send-time breakdown and, when there is no
        slot, `unavailable_reason` and the next sending day to try.
    """
    limits = limits or read_sending_limits(db)
    zone = zone or load_zone(read_default_timezone(db))
    window_start = parse_window_time(limits.window_start)
    window_end = parse_window_time(limits.window_end)
    current = now()
    day_start = local_to_utc(target_date, time(0, 0), zone)
    day_end = local_to_utc(target_date + timedelta(days=1), time(0, 0), zone)
    window_end_utc = local_to_utc(target_date, window_end, zone)

    existing, waiting_times = load_mailbox_day(db, mailbox_id, day_start, day_end)
    blocks = busy_blocks(waiting_times, SEND_INTERVAL + GRAPH_SEND_OVERHEAD)
    # The campaign's own duration only: queued emails are handled by the overlap check below.
    send_time = _send_duration(eligible_lead_count, limits.mailbox_hourly_cap)
    required = send_time + SAFETY_BUFFER
    remaining_daily = limits.mailbox_daily_cap - existing

    slots: list[StartSlot] = []
    blocked_by_queue = False
    if (
        is_business_day(target_date)
        and eligible_lead_count > 0
        and eligible_lead_count <= remaining_daily
    ):
        for local_time in _candidate_times(window_start, window_end):
            start_at = local_to_utc(target_date, local_time, zone)
            if start_at < current or start_at + required > window_end_utc:
                continue
            if not _is_free_on_mailbox(start_at, send_time, blocks, window_end_utc):
                blocked_by_queue = True
                continue
            slots.append(
                StartSlot(
                    start_at=start_at,
                    start_local=local_time.strftime("%H:%M"),
                    estimated_finish_at=start_at + send_time,
                    finish_with_buffer_at=start_at + required,
                )
            )

    # "Start now" is offered only for today, inside the window, and under the same rules as a
    # slot (cap room and the batch plus buffer ending before the window end).
    window_start_utc = local_to_utc(target_date, window_start, zone)
    start_now = (
        target_date == current.astimezone(zone).date()  # never on a future day (T-373)
        and is_business_day(target_date)
        and 0 < eligible_lead_count <= remaining_daily
        and window_start_utc <= current < window_end_utc
        and current + required <= window_end_utc
        and _is_free_on_mailbox(current, send_time, blocks, window_end_utc)
    )

    reason = None
    if not slots:
        window_left = window_end_utc - max(current, local_to_utc(target_date, window_start, zone))
        reason = (
            "There are no eligible leads to send."
            if eligible_lead_count <= 0
            else _empty_reason(
                target_date=target_date,
                today=current.astimezone(zone).date(),
                emails=eligible_lead_count,
                remaining_daily=remaining_daily,
                daily_cap=limits.mailbox_daily_cap,
                window_left=window_left,
                required=required,
                send_time=send_time,
                window_text=f"{limits.window_start}-{limits.window_end}",
                blocked_by_queue=blocked_by_queue,
            )
        )
    return AvailableSlotsResponse(
        slots=slots,
        timezone=zone.key,
        window_start_local=limits.window_start,
        window_end_local=limits.window_end,
        estimated_send_minutes=_minutes_of(send_time),
        buffer_minutes=_minutes_of(SAFETY_BUFFER),
        total_required_minutes=_minutes_of(required),
        unavailable_reason=reason,
        next_available_date=add_business_days(target_date, 1),
        start_now_available=start_now,
        start_now_finish_at=current + send_time if start_now else None,
    )


def validate_start_slot(
    db: Session,
    *,
    mailbox_id: uuid.UUID,
    eligible_lead_count: int,
    scheduled_start_at: datetime,
    limits: SendingLimits | None = None,
) -> None:
    """Refuse a start time that is not a currently available slot (past, off-grid or too late).

    `limits` are the campaign's effective settings, so the slot list matches the one the rep saw.

    Raises:
        InvalidStartSlotError: `scheduled_start_at` is naive or not in the slot list of its day.
    """
    if scheduled_start_at.tzinfo is None:
        raise InvalidStartSlotError
    zone = load_zone(read_default_timezone(db))
    day = scheduled_start_at.astimezone(zone).date()
    offered = get_available_start_slots(
        db,
        mailbox_id=mailbox_id,
        eligible_lead_count=eligible_lead_count,
        target_date=day,
        zone=zone,
        limits=limits,
    )
    wanted = scheduled_start_at.astimezone(UTC)
    if wanted not in {slot.start_at.astimezone(UTC) for slot in offered.slots}:
        raise InvalidStartSlotError
