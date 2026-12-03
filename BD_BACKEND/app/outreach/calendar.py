"""Send calendar: which time zone a lead is in, the sending window and business days (M5-A3).

Needed because every send must land inside Monday to Friday office hours in the prospect's own
zone (D-014, D-083), and follow-ups are due 3 and 7 calendar days after step 1, rolling weekend
dates forward to Monday (D-082). This is where daylight-saving bugs live, so it is pure date
logic: no database, no network, and it never reads the clock (callers pass instants in). The
planner (M5-A4) and the scheduler (M5-A5) call resolve_zone(), next_send_slot() and
follow_up_due(); local time is converted only here (m5.md section 12, rule 5). Everything returned
is UTC.

Rules (M5-A3 plan, decisions 1 to 7):
- Zone order: the lead's own valid zone, then the built-in country table, then the default zone.
  A stored zone name that is not a real IANA name is ignored, never an error.
- The window is wall-clock time in the lead's zone, start inclusive and end exclusive. A window
  time that does not exist (spring-forward gap) moves to the first instant that exists; an
  ambiguous one (fall-back overlap) takes its first occurrence.
- A follow-up is due at the window start N calendar days after the lead-local date of step 1's
  actual send, rolled forward to Monday when that date is Saturday or Sunday (no holiday calendar,
  D-083).
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from functools import cache
from typing import Final
from zoneinfo import ZoneInfo, available_timezones

# Calendar days after step 1 at which each follow-up is due (D-082; weekend targets roll forward
# to Monday). Step 3 is counted from step 1, not from step 2.
FOLLOW_UP_CALENDAR_DAYS: Final[dict[int, int]] = {2: 3, 3: 7}

# Monday to Friday are business days (date.weekday() counts Monday as 0).
FIRST_NON_BUSINESS_WEEKDAY: Final = 5

# A valid window has a slot within a week (two weekend days and, at worst, one day on which a
# DST jump removes the window). Checking this many days keeps the search bounded.
MAX_SEARCH_DAYS: Final = 8

# Built-in country to zone table (decision 6). India is a single zone, so the state is not needed;
# a multi-zone country would add a state key here. Keys are lowercase; a lead's own zone and the
# default zone cover everything else.
COUNTRY_ZONES: Final[dict[str, str]] = {
    "india": "Asia/Kolkata",
    "in": "Asia/Kolkata",
}


class ZoneSource(StrEnum):
    """Where a lead's zone came from, so the planner can flag leads that used the default."""

    LEAD = "lead"  # the lead's own stored zone
    DERIVED = "derived"  # the built-in country table
    DEFAULT = "default"  # the global default zone setting


@dataclass(frozen=True, slots=True)
class ResolvedZone:
    """The zone to schedule a lead in and where it came from."""

    zone: ZoneInfo
    source: ZoneSource


@cache
def _known_zone_names() -> frozenset[str]:
    """Every IANA zone name the installed zone data offers (computed once)."""
    return frozenset(available_timezones())


def is_valid_zone_name(name: object) -> bool:
    """True when `name` is exactly the name of an installed IANA zone.

    Matching is exact on every platform, so "asia/kolkata" is rejected the same way everywhere.
    """
    return isinstance(name, str) and name in _known_zone_names()


def load_zone(name: str) -> ZoneInfo:
    """Return the zone with this IANA name.

    Raises:
        ValueError: the name is not an installed IANA zone.
    """
    if not is_valid_zone_name(name):
        raise ValueError("not a valid IANA time zone name")
    return ZoneInfo(name)


def resolve_zone(
    person_timezone: str | None, country: str | None, default_zone: ZoneInfo
) -> ResolvedZone:
    """Pick the zone to schedule a lead in (D-014, D-078).

    Order: the lead's own valid zone, then the country table, then `default_zone`. An invalid
    stored zone name is treated as missing, so one bad row never stops sending.
    """
    if is_valid_zone_name(person_timezone):
        return ResolvedZone(ZoneInfo(str(person_timezone)), ZoneSource.LEAD)
    zone_name = COUNTRY_ZONES.get((country or "").strip().casefold())
    if zone_name is not None:
        return ResolvedZone(ZoneInfo(zone_name), ZoneSource.DERIVED)
    return ResolvedZone(default_zone, ZoneSource.DEFAULT)


def is_business_day(day: date) -> bool:
    """True for Monday to Friday (no holiday calendar, D-083)."""
    return day.weekday() < FIRST_NON_BUSINESS_WEEKDAY


def add_business_days(start: date, days: int) -> date:
    """The date `days` business days after `start`; weekends are skipped.

    Raises:
        ValueError: `days` is negative.
    """
    if days < 0:
        raise ValueError("days must not be negative")
    current = start
    remaining = days
    while remaining:
        current += timedelta(days=1)
        if is_business_day(current):
            remaining -= 1
    return current


def add_calendar_days_skip_weekend(start: date, days: int) -> date:
    """The date `days` calendar days after `start`, rolled forward to Monday if on a weekend.

    Raises:
        ValueError: `days` is negative.
    """
    if days < 0:
        raise ValueError("days must not be negative")
    target = start + timedelta(days=days)
    # date.weekday(): Mon=0..Fri=4, Sat=5 (+2 -> Mon), Sun=6 (+1 -> Mon).
    if target.weekday() >= FIRST_NON_BUSINESS_WEEKDAY:
        return target + timedelta(days=7 - target.weekday())
    return target


def parse_window_time(text: str) -> time:
    """Turn a 24-hour "HH:MM" text (the A1 setting format) into a time of day.

    Raises:
        ValueError: the text is not a valid HH:MM time.
    """
    if len(text) != len("HH:MM") or text[2] != ":":
        raise ValueError("window time must be written HH:MM")
    return time.fromisoformat(text)


def _require_aware(moment: datetime) -> None:
    """Refuse a naive datetime: it could be read as the wrong zone.

    Raises:
        ValueError: the datetime carries no time zone.
    """
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")


def _first_instant_after_gap(naive: datetime, zone: ZoneInfo) -> datetime:
    """UTC instant of the transition that skips the wall time `naive` (spring forward).

    The wall time does not exist, so the first instant that does is the moment the clocks jump.
    zoneinfo reports the offset before the jump for fold=0 and the offset after it for fold=1
    (PEP 495); the jump instant lies between the two readings, found by bisection on whole
    seconds (transitions happen on whole seconds).
    """
    before = zone.utcoffset(naive.replace(tzinfo=zone, fold=0))
    after = zone.utcoffset(naive.replace(tzinfo=zone, fold=1))
    assert before is not None and after is not None  # a ZoneInfo always has an offset
    low = int((naive.replace(tzinfo=UTC) - after).timestamp())  # still before the jump
    high = int((naive.replace(tzinfo=UTC) - before).timestamp())  # already after it
    while high - low > 1:
        middle = (low + high) // 2
        if datetime.fromtimestamp(middle, UTC).astimezone(zone).utcoffset() == after:
            high = middle
        else:
            low = middle
    return datetime.fromtimestamp(high, UTC)


def local_to_utc(day: date, at: time, zone: ZoneInfo) -> datetime:
    """UTC instant of the local wall time `at` on `day` (decision 5).

    A time inside a spring-forward gap becomes the first instant that exists; an ambiguous
    fall-back time takes its first occurrence.
    """
    naive = datetime.combine(day, at)
    instant = naive.replace(tzinfo=zone).astimezone(UTC)  # fold=0: the first occurrence
    if instant.astimezone(zone).replace(tzinfo=None) != naive:
        return _first_instant_after_gap(naive, zone)
    return instant


def window_bounds(
    day: date, zone: ZoneInfo, window_start: time, window_end: time
) -> tuple[datetime, datetime]:
    """UTC start and end of the sending window on a local `day` (start in, end out).

    Raises:
        ValueError: the window does not start before it ends.
    """
    if window_start >= window_end:
        raise ValueError("the window must start before it ends")
    return (
        local_to_utc(day, window_start, zone),
        local_to_utc(day, window_end, zone),
    )


def next_send_slot(
    after: datetime, zone: ZoneInfo, window_start: time, window_end: time
) -> datetime:
    """The earliest allowed send instant at or after `after`, in UTC.

    Allowed means a business day in `zone`, from the window start (included) to the window end
    (excluded). An instant already inside the window is returned unchanged.

    Raises:
        ValueError: `after` is naive, the window is invalid, or no slot exists within a week.
    """
    _require_aware(after)
    first_day = after.astimezone(zone).date()
    for offset in range(MAX_SEARCH_DAYS):
        day = first_day + timedelta(days=offset)
        if not is_business_day(day):
            continue
        start, end = window_bounds(day, zone, window_start, window_end)
        if end <= start:
            continue  # a DST jump removed the whole window that day (for example Samoa, 2011)
        if after < start:
            return start
        if after < end:  # start <= after < end: already inside the window
            return after.astimezone(UTC)
    raise ValueError("no sending slot within a week")  # unreachable for a valid window


def follow_up_due(
    step_one_sent_at: datetime, step: int, zone: ZoneInfo, window_start: time
) -> datetime:
    """When follow-up `step` (2 or 3) becomes due, in UTC (D-082).

    It is the window start `N` calendar days after the lead-local date of step 1's actual send
    (N is 3 for step 2 and 7 for step 3, both counted from step 1), rolled forward to Monday if
    that date falls on Saturday or Sunday. The scheduler (M5-A5) places the message inside the
    window under the limits; this only says when it may start.

    Raises:
        ValueError: `step` is not 2 or 3, or `step_one_sent_at` is naive.
    """
    _require_aware(step_one_sent_at)
    if step not in FOLLOW_UP_CALENDAR_DAYS:
        raise ValueError("only steps 2 and 3 have a due date")
    sent_day = step_one_sent_at.astimezone(zone).date()
    due_day = add_calendar_days_skip_weekend(sent_day, FOLLOW_UP_CALENDAR_DAYS[step])
    return local_to_utc(due_day, window_start, zone)
