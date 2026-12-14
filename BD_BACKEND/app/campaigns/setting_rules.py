"""Bounds and cross-field rules for the sending limits (T-361).

Needed so the admin's global Sending limits form and a rep's per-campaign override are checked
by exactly one rule set: fixed ranges, the sending-window-dependent hourly ceiling and the
cadence-versus-minimum-gap check. Pure functions with no database access; outreach.settings
(global PUT) and outreach.campaign_settings (campaign create / override) both call
validate_limit_rules(), and the field-level messages it returns become the 422 `field_errors`
that the frontend shows under each input.
"""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from app.campaigns.setting_override import (
    ALLOWED_STEP_COUNTS,
    InvalidSequenceDayGapsError,
    parse_sequence_day_gaps,
)

WINDOW_FORMAT: Final = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")  # 24-hour "HH:MM"
MINUTES_PER_HOUR: Final = 60
MIN_WINDOW_MINUTES: Final = 60  # a shorter window leaves no usable sending time
DAILY_CEILING: Final = 960  # the hard per-account daily cap (also the numerator of the hourly cap)


@dataclass(frozen=True, slots=True)
class Bound:
    """An inclusive whole-number range and the fixed message shown when a value is outside it."""

    minimum: int
    maximum: int
    message: str


# Field (SendingLimits name) -> approved range. The hourly cap has its own window-dependent
# ceiling below; its structural range here only rejects nonsense such as 0 or 10,000.
BOUNDS: Final[dict[str, Bound]] = {
    "mailbox_daily_cap": Bound(
        1, DAILY_CEILING, "Maximum emails per day must be between 1 and 960."
    ),
    "mailbox_hourly_cap": Bound(1, DAILY_CEILING, "Maximum emails per hour must be at least 1."),
    "person_contact_limit": Bound(3, 4, "Must be between 3 and 4 emails per contact in 30 days."),
    "min_gap_business_days": Bound(1, 7, "Must be between 1 and 7 working days."),
    "company_daily_cap": Bound(2, 5, "Must be between 2 and 5 contacts per company per day."),
    "cooling_off_days": Bound(45, 120, "Cooling period must be between 45 and 120 days."),
}
MSG_WINDOW_FORMAT: Final = "Enter a 24-hour time written HH:MM."
MSG_WINDOW_LENGTH: Final = (
    "The sending window must end at least 60 minutes after it starts (same day)."
)
HOURLY_ABOVE_DAILY_MESSAGE: Final = "Hourly limit must not be above the daily limit."


def is_whole_number(value: object) -> bool:
    """True for an int that is not a bool (JSON true must not pass as 1)."""
    return isinstance(value, int) and not isinstance(value, bool)


def window_minutes(start: str, end: str) -> int:
    """Length of the sending window in minutes for two already validated "HH:MM" texts."""
    start_hours, start_minutes = start.split(":")
    end_hours, end_minutes = end.split(":")
    return (int(end_hours) * 60 + int(end_minutes)) - (int(start_hours) * 60 + int(start_minutes))


def hours_text(minutes: int) -> str:
    """The window length as shown to people: "8" for whole hours, "7.5" otherwise."""
    hours = minutes / MINUTES_PER_HOUR
    return str(int(hours)) if minutes % MINUTES_PER_HOUR == 0 else f"{hours:.1f}"


def graceful_hourly_cap(daily_cap: int, minutes: int) -> int:
    """Smallest hourly cap that can still deliver `daily_cap` over the window: ceil(daily/hours)."""
    return math.ceil(daily_cap * MINUTES_PER_HOUR / minutes)


def dynamic_max_hourly_cap(daily_cap: int, minutes: int) -> int:
    """Highest allowed hourly cap: the daily cap, or what 960/day allows over the window."""
    return min(daily_cap, math.ceil(DAILY_CEILING * MINUTES_PER_HOUR / minutes))


def hourly_cap_reaches_daily(hourly_cap: int, daily_cap: int, minutes: int) -> bool:
    """True when `hourly_cap` per hour across the window can deliver the whole daily cap."""
    return hourly_cap >= graceful_hourly_cap(daily_cap, minutes)


def unreachable_daily_message(hourly_cap: int, daily_cap: int, start: str, end: str) -> str:
    """The warning text for an hourly cap too low to ever reach the daily cap."""
    minutes = window_minutes(start, end)
    hours = hours_text(minutes)
    return (
        f"At {hourly_cap}/hr across an {hours}-hour window ({start}-{end}), at most "
        f"{hourly_cap * minutes // MINUTES_PER_HOUR} emails can send per day, so your daily "
        f"limit of {daily_cap} cannot be reached. Set the hourly limit to at least "
        f"{graceful_hourly_cap(daily_cap, minutes)}/hr or reduce the daily limit."
    )


def _gap_errors(
    gaps_text: object,
    min_gap_days: int | None,
    max_steps: int | None,
    *,
    global_limits: bool = False,
) -> str | None:
    """The first cadence problem: format, a gap under the minimum, or too many steps.

    Each value after the first is the wait after the previous step (the "0,3,7" format), so it
    is the gap between that step and the one before it.
    """
    try:
        gaps = parse_sequence_day_gaps(gaps_text, check_count=False)  # type: ignore[arg-type]
    except InvalidSequenceDayGapsError as error:
        return str(error)
    # The step count must equal the per-contact limit (3 or 4), e.g. 0,3,7,9 only when it is 4.
    if max_steps is None:
        if len(gaps) not in ALLOWED_STEP_COUNTS:
            return "Sequence schedule must have 3 or 4 steps (e.g., 0,3,7)."
    elif len(gaps) != max_steps:
        example = "0,3,7,9" if max_steps == 4 else "0,3,7"
        if global_limits:
            # A rep cannot change the contact limit, so name who set it (T-364).
            return (
                f"The Admin's global limit is {max_steps} emails per contact in 30 days, so the "
                f"follow-up schedule must have exactly {max_steps} steps (e.g., {example})."
            )
        return (
            f"Sequence schedule must have exactly {max_steps} steps to match 'Maximum emails to "
            f"one contact in 30 days' (e.g., {example})."
        )
    if min_gap_days is not None:
        for index, gap in enumerate(gaps[1:], start=1):
            if gap < min_gap_days:
                if global_limits:
                    return (
                        f"Unacceptable sequence gap: Step {index} to Step {index + 1} has a "
                        f"{gap}-day gap, which violates the Admin's global minimum of "
                        f"{min_gap_days} days between emails to the same contact."
                    )
                return (
                    f"Unacceptable sequence gap: Step {index} to Step {index + 1} has a "
                    f"{gap}-day gap, which violates the minimum {min_gap_days} days between "
                    "emails to the same contact."
                )
    return None


def validate_limit_rules(
    values: Mapping[str, object], *, global_limits: bool = False
) -> dict[str, str]:
    """Check a complete set of limits; return field name -> one fixed message (empty = valid).

    `values` holds every SendingLimits field (mailbox_daily_cap ... sequence_day_gaps). Messages
    never echo the submitted input. Cross-field rules run only when the fields they compare are
    themselves valid, so one typo does not bury the user in follow-on errors.
    """
    errors: dict[str, str] = {}
    for field, bound in BOUNDS.items():
        value = values[field]
        if not (is_whole_number(value) and bound.minimum <= value <= bound.maximum):  # type: ignore[operator]
            errors[field] = bound.message
    for field in ("window_start", "window_end"):
        value = values[field]
        if not (isinstance(value, str) and WINDOW_FORMAT.match(value)):
            errors[field] = MSG_WINDOW_FORMAT

    minutes: int | None = None
    if "window_start" not in errors and "window_end" not in errors:
        minutes = window_minutes(str(values["window_start"]), str(values["window_end"]))
        if minutes < MIN_WINDOW_MINUTES:
            errors["window_end"] = MSG_WINDOW_LENGTH
            minutes = None

    daily, hourly = values["mailbox_daily_cap"], values["mailbox_hourly_cap"]
    if "mailbox_daily_cap" not in errors and "mailbox_hourly_cap" not in errors:
        if hourly > daily:  # type: ignore[operator]
            errors["mailbox_hourly_cap"] = HOURLY_ABOVE_DAILY_MESSAGE
        elif minutes is not None and hourly > dynamic_max_hourly_cap(daily, minutes):  # type: ignore[arg-type]
            ceiling = dynamic_max_hourly_cap(daily, minutes)  # type: ignore[arg-type]
            errors["mailbox_hourly_cap"] = (
                f"Unacceptable hourly limit: With a {hours_text(minutes)}-hour sending window and "
                f"960/day ceiling, the maximum allowed hourly cap is {ceiling}/hr."
            )

    min_gap = None if "min_gap_business_days" in errors else values["min_gap_business_days"]
    max_steps = None if "person_contact_limit" in errors else values["person_contact_limit"]
    gaps_problem = _gap_errors(
        values["sequence_day_gaps"],  # type: ignore[arg-type]
        min_gap,
        max_steps,
        global_limits=global_limits,
    )
    if gaps_problem:
        errors["sequence_day_gaps"] = gaps_problem
    return errors


def bounds_payload() -> dict[str, dict[str, int]]:
    """The fixed ranges as plain dicts for the API, so the screens never hard-code them."""
    return {
        field: {"minimum": bound.minimum, "maximum": bound.maximum}
        for field, bound in BOUNDS.items()
    }
