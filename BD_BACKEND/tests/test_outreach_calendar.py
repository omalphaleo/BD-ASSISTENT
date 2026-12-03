"""Tests of the send calendar: zones, sending window, business days and follow-up dates (M5-A3).

Needed because every send must land inside Monday to Friday office hours in the prospect's zone
(D-014, D-083) and follow-ups are due 3 and 7 calendar days after step 1 with weekend targets
rolled forward to Monday (D-082); daylight-saving bugs would mean emails at night or on the wrong
day. The calendar is pure date logic, so these tests need no database. All instants are synthetic;
expected UTC values are worked out from each zone's offset in the comment beside it.
"""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from app.outreach import calendar
from app.outreach.calendar import ZoneSource
from app.outreach.settings import MIN_FOLLOW_UP_BUSINESS_GAP

KOLKATA = ZoneInfo("Asia/Kolkata")  # UTC+05:30, no daylight saving
NEW_YORK = ZoneInfo("America/New_York")  # UTC-05:00 in winter, UTC-04:00 in summer
LOS_ANGELES = ZoneInfo("America/Los_Angeles")  # UTC-08:00 in winter (west of UTC)
AUCKLAND = ZoneInfo("Pacific/Auckland")  # UTC+13:00 in December (east of UTC)
JERUSALEM = ZoneInfo("Asia/Jerusalem")  # spring-forward happens on a Friday
APIA = ZoneInfo("Pacific/Apia")  # skipped Friday 30 December 2011 entirely
START = time(9, 0)
END = time(17, 0)


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0):
    """A UTC instant (short form for the many expected values below)."""
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def slot(after: datetime, zone: ZoneInfo = KOLKATA) -> datetime:
    """next_send_slot with the default 09:00 to 17:00 window."""
    return calendar.next_send_slot(after, zone, START, END)


# --- Zone names and zone data ---


def test_zone_data_is_installed_for_the_zones_used() -> None:
    """Zone data is present: a missing tzdata package would fail here, not in production."""
    assert calendar.load_zone("Asia/Kolkata").key == "Asia/Kolkata"
    assert calendar.load_zone("America/New_York").key == "America/New_York"


@pytest.mark.parametrize(
    "name", ["IST", "", "Karnataka", "asia/kolkata", "A" * 200, "America", None, 5]
)
def test_invalid_zone_names_are_rejected(name: object) -> None:
    """Abbreviations, wrong case, directories, junk and non-text are not valid zone names."""
    assert not calendar.is_valid_zone_name(name)


def test_load_zone_rejects_an_invalid_name() -> None:
    """load_zone raises ValueError for a name that is not an installed IANA zone."""
    with pytest.raises(ValueError):
        calendar.load_zone("IST")


# --- resolve_zone: lead zone, then country table, then default (decision 1, 6, 7) ---


def test_the_leads_own_valid_zone_wins_over_the_country() -> None:
    """A stored zone is used even when the country would give another one; source is LEAD."""
    resolved = calendar.resolve_zone("America/New_York", "India", KOLKATA)
    assert (resolved.zone.key, resolved.source) == ("America/New_York", ZoneSource.LEAD)


@pytest.mark.parametrize("country", ["India", " india ", "INDIA", "IN"])
def test_india_resolves_from_the_country_table(country: str) -> None:
    """India (any spelling of the name or code) gives Asia/Kolkata, source DERIVED."""
    resolved = calendar.resolve_zone(None, country, NEW_YORK)
    assert (resolved.zone.key, resolved.source) == ("Asia/Kolkata", ZoneSource.DERIVED)


@pytest.mark.parametrize("country", [None, "", "France"])
def test_unknown_or_missing_country_uses_the_default_zone(country: str | None) -> None:
    """A country outside the table, or none, uses the default zone and says so (DEFAULT)."""
    resolved = calendar.resolve_zone(None, country, NEW_YORK)
    assert (resolved.zone.key, resolved.source) == ("America/New_York", ZoneSource.DEFAULT)


@pytest.mark.parametrize("stored", ["IST", "", "Karnataka", "asia/kolkata", "x" * 64])
def test_an_invalid_stored_zone_is_treated_as_missing(stored: str) -> None:
    """A junk stored zone never raises: it falls through to the country table, then default."""
    derived = calendar.resolve_zone(stored, "India", NEW_YORK)
    assert derived.source == ZoneSource.DERIVED
    fallback = calendar.resolve_zone(stored, None, NEW_YORK)
    assert fallback.source == ZoneSource.DEFAULT


# --- Business days (decision 4) ---


def test_three_and_seven_business_days_from_a_monday() -> None:
    """Monday 7 Dec 2026 + 3 is Thursday 10 Dec; + 7 is Wednesday 16 Dec (9 calendar days)."""
    monday = date(2026, 12, 7)
    assert calendar.add_business_days(monday, 3) == date(2026, 12, 10)
    last = calendar.add_business_days(monday, 7)
    assert last == date(2026, 12, 16)
    assert (last - monday).days == 9  # the "about 9 calendar days" of D-029 and D-082


def test_business_days_skip_the_weekend_from_a_friday() -> None:
    """Friday 4 Dec 2026 + 3 is Wednesday 9 Dec; + 7 is Tuesday 15 Dec."""
    friday = date(2026, 12, 4)
    assert calendar.add_business_days(friday, 3) == date(2026, 12, 9)
    assert calendar.add_business_days(friday, 7) == date(2026, 12, 15)


def test_zero_business_days_is_the_same_day_and_a_weekend_start_rolls_forward() -> None:
    """+0 changes nothing; one business day after Saturday is Monday."""
    assert calendar.add_business_days(date(2026, 12, 7), 0) == date(2026, 12, 7)
    assert calendar.add_business_days(date(2026, 12, 5), 1) == date(2026, 12, 7)


def test_negative_business_days_are_refused() -> None:
    """A negative count is a programming error and raises ValueError."""
    with pytest.raises(ValueError):
        calendar.add_business_days(date(2026, 12, 7), -1)


def test_weekdays_are_business_days_and_weekends_are_not() -> None:
    """Monday to Friday count; Saturday and Sunday do not (no holiday calendar, D-083)."""
    flags = [calendar.is_business_day(date(2026, 12, d)) for d in range(7, 14)]
    assert flags == [True, True, True, True, True, False, False]


def test_calendar_days_roll_weekend_targets_forward_to_monday() -> None:
    """+3 and +7 calendar days count weekends, rolling Sat/Sun targets forward to Monday."""
    assert calendar.add_calendar_days_skip_weekend(date(2026, 12, 7), 3) == date(2026, 12, 10)
    assert calendar.add_calendar_days_skip_weekend(date(2026, 12, 7), 7) == date(2026, 12, 14)
    # Wednesday +3 = Saturday -> Monday; Thursday +3 = Sunday -> Monday; Friday +3 = Monday
    assert calendar.add_calendar_days_skip_weekend(date(2026, 12, 2), 3) == date(2026, 12, 7)
    assert calendar.add_calendar_days_skip_weekend(date(2026, 12, 3), 3) == date(2026, 12, 7)
    assert calendar.add_calendar_days_skip_weekend(date(2026, 12, 4), 3) == date(2026, 12, 7)
    assert calendar.add_calendar_days_skip_weekend(date(2026, 12, 4), 7) == date(2026, 12, 11)
    assert calendar.add_calendar_days_skip_weekend(date(2026, 12, 5), 0) == date(2026, 12, 7)


def test_negative_calendar_days_are_refused() -> None:
    """A negative calendar-day offset raises ValueError."""
    with pytest.raises(ValueError):
        calendar.add_calendar_days_skip_weekend(date(2026, 12, 7), -1)


def test_min_follow_up_gap_matches_friday_to_monday_business_days() -> None:
    """Friday step 1 -> Monday step 2 is 1 business day, matching the settings conflict guard."""
    assert MIN_FOLLOW_UP_BUSINESS_GAP == 1
    assert calendar.add_business_days(date(2026, 12, 4), MIN_FOLLOW_UP_BUSINESS_GAP) == date(
        2026, 12, 7
    )


# --- Window text ---


def test_window_time_parses_hh_mm() -> None:
    """The A1 text format becomes a time of day."""
    assert calendar.parse_window_time("09:30") == time(9, 30)


@pytest.mark.parametrize("text", ["9:00", "24:00", "09-00", "0900", "09:60", ""])
def test_bad_window_text_is_refused(text: str) -> None:
    """Anything but a valid 24-hour HH:MM raises ValueError."""
    with pytest.raises(ValueError):
        calendar.parse_window_time(text)


def test_a_window_must_start_before_it_ends() -> None:
    """Equal or reversed window times raise ValueError."""
    for start, end in ((time(9), time(9)), (time(17), time(9))):
        with pytest.raises(ValueError):
            calendar.window_bounds(date(2026, 12, 7), KOLKATA, start, end)


# --- next_send_slot: boundaries, weekends, east and west of UTC (decision 5) ---


def test_start_of_window_is_inside() -> None:
    """09:00:00 IST on Monday (03:30Z) is allowed and returned unchanged."""
    assert slot(utc(2026, 12, 7, 3, 30)) == utc(2026, 12, 7, 3, 30)


def test_one_second_before_the_start_waits_for_the_start() -> None:
    """08:59:59 IST (03:29:59Z) is moved to 09:00 IST the same day."""
    assert slot(utc(2026, 12, 7, 3, 29, 59)) == utc(2026, 12, 7, 3, 30)


def test_one_second_before_the_end_is_inside_and_the_end_is_outside() -> None:
    """16:59:59 IST (11:29:59Z) is allowed; 17:00:00 IST (11:30Z) goes to Tuesday 09:00 IST."""
    assert slot(utc(2026, 12, 7, 11, 29, 59)) == utc(2026, 12, 7, 11, 29, 59)
    assert slot(utc(2026, 12, 7, 11, 30)) == utc(2026, 12, 8, 3, 30)


def test_friday_evening_and_the_weekend_roll_to_monday_morning() -> None:
    """After Friday's window, and on Saturday or Sunday, the next slot is Monday 09:00 IST."""
    monday_start = utc(2026, 12, 7, 3, 30)
    assert slot(utc(2026, 12, 4, 12, 0)) == monday_start  # Friday 17:30 IST
    assert slot(utc(2026, 12, 5, 6, 0)) == monday_start  # Saturday
    assert slot(utc(2026, 12, 6, 6, 0)) == monday_start  # Sunday


def test_the_local_date_decides_not_the_utc_date() -> None:
    """Sunday 20:00Z is already Monday 01:30 IST, so the slot is Monday 09:00 IST (03:30Z)."""
    assert slot(utc(2026, 12, 6, 20, 0)) == utc(2026, 12, 7, 3, 30)


def test_zone_east_of_utc() -> None:
    """Auckland (+13 in December): Monday 08:00 local (Sunday 19:00Z) waits for 09:00 (20:00Z)."""
    assert slot(utc(2026, 12, 6, 19, 0), AUCKLAND) == utc(2026, 12, 6, 20, 0)


def test_zone_west_of_utc() -> None:
    """Los Angeles (-8): Friday 17:00 local (Saturday 01:00Z) is the end, so Monday 17:00Z."""
    assert slot(utc(2026, 12, 5, 0, 59, 59), LOS_ANGELES) == utc(2026, 12, 5, 0, 59, 59)
    assert slot(utc(2026, 12, 5, 1, 0), LOS_ANGELES) == utc(2026, 12, 7, 17, 0)


def test_a_naive_datetime_is_refused() -> None:
    """A datetime without a zone could be read wrongly, so it raises ValueError."""
    with pytest.raises(ValueError):
        calendar.next_send_slot(datetime(2026, 12, 7, 10, 0), KOLKATA, START, END)


# --- Daylight saving (decision 5) ---


def test_spring_forward_moves_the_window_one_hour_earlier_in_utc() -> None:
    """New York 09:00 to 17:00 is 14:00Z-22:00Z on Fri 6 Mar 2026 and 13:00Z-21:00Z on Mon 9 Mar."""
    assert calendar.window_bounds(date(2026, 3, 6), NEW_YORK, START, END) == (
        utc(2026, 3, 6, 14),
        utc(2026, 3, 6, 22),
    )
    assert calendar.window_bounds(date(2026, 3, 9), NEW_YORK, START, END) == (
        utc(2026, 3, 9, 13),
        utc(2026, 3, 9, 21),
    )


def test_friday_before_spring_forward_rolls_to_monday_in_summer_time() -> None:
    """After Fri 6 Mar 17:00 EST (22:00Z) the next slot is Mon 9 Mar 09:00 EDT (13:00Z)."""
    assert slot(utc(2026, 3, 6, 22, 0), NEW_YORK) == utc(2026, 3, 9, 13, 0)


def test_friday_before_fall_back_rolls_to_monday_in_winter_time() -> None:
    """After Fri 30 Oct 17:00 EDT (21:00Z) the next slot is Mon 2 Nov 09:00 EST (14:00Z)."""
    assert slot(utc(2026, 10, 30, 21, 0), NEW_YORK) == utc(2026, 11, 2, 14, 0)


def test_a_time_inside_the_spring_forward_gap_moves_to_the_first_instant_that_exists() -> None:
    """02:30 on 8 Mar 2026 in New York does not exist; the jump itself is 07:00Z (03:00 EDT)."""
    expected = utc(2026, 3, 8, 7, 0)
    assert calendar.local_to_utc(date(2026, 3, 8), time(2, 30), NEW_YORK) == expected
    assert calendar.local_to_utc(date(2026, 3, 8), time(2, 0), NEW_YORK) == expected
    assert calendar.local_to_utc(date(2026, 3, 8), time(3, 0), NEW_YORK) == expected


def test_an_ambiguous_fall_back_time_takes_its_first_occurrence() -> None:
    """01:30 on 1 Nov 2026 in New York happens twice; the first (EDT, UTC-4) is 05:30Z."""
    first = calendar.local_to_utc(date(2026, 11, 1), time(1, 30), NEW_YORK)
    assert first == utc(2026, 11, 1, 5, 30)


def test_a_window_inside_the_gap_on_a_weekday_is_one_real_hour() -> None:
    """Israel jumped 02:00 to 03:00 on Fri 27 Mar 2026; a 02:00-04:00 window is 00:00Z-01:00Z."""
    assert calendar.window_bounds(date(2026, 3, 27), JERUSALEM, time(2), time(4)) == (
        utc(2026, 3, 27, 0),
        utc(2026, 3, 27, 1),
    )
    slot_ = calendar.next_send_slot(utc(2026, 3, 26, 22, 0), JERUSALEM, time(2), time(4))
    assert slot_ == utc(2026, 3, 27, 0, 0)


def test_a_day_with_no_window_is_skipped() -> None:
    """Samoa skipped Fri 30 Dec 2011; after Thursday's window the next slot is Mon 2 Jan 09:00."""
    after = utc(2011, 12, 30, 3, 0)  # Thursday 29 Dec 17:00 local (UTC-10), the end
    assert slot(after, APIA) == utc(2012, 1, 1, 19, 0)  # Monday 2 Jan 09:00 at UTC+14


# --- follow_up_due (decision 4) ---


def test_follow_ups_are_due_at_the_window_start_three_and_seven_calendar_days_later() -> None:
    """Step 1 on Mon 7 Dec 2026 10:30 IST: step 2 Thu 10 Dec 09:00 IST, step 3 Mon 14 Dec 09:00."""
    sent = utc(2026, 12, 7, 5, 0)
    assert calendar.follow_up_due(sent, 2, KOLKATA, START) == utc(2026, 12, 10, 3, 30)
    assert calendar.follow_up_due(sent, 3, KOLKATA, START) == utc(2026, 12, 14, 3, 30)


def test_follow_ups_after_a_thursday_or_friday_send_roll_weekends_to_monday() -> None:
    """Thu 3 Dec (+3 = Sun) and Fri 4 Dec (+3 = Mon) both land on Mon 7 Dec 09:00 IST."""
    thu_due_2 = calendar.follow_up_due(utc(2026, 12, 3, 5, 0), 2, KOLKATA, START)
    thu_due_3 = calendar.follow_up_due(utc(2026, 12, 3, 5, 0), 3, KOLKATA, START)
    fri_due_2 = calendar.follow_up_due(utc(2026, 12, 4, 11, 0), 2, KOLKATA, START)
    fri_due_3 = calendar.follow_up_due(utc(2026, 12, 4, 11, 0), 3, KOLKATA, START)
    assert thu_due_2 == utc(2026, 12, 7, 3, 30)
    assert thu_due_3 == utc(2026, 12, 10, 3, 30)
    assert fri_due_2 == utc(2026, 12, 7, 3, 30)
    assert fri_due_3 == utc(2026, 12, 11, 3, 30)


def test_the_count_starts_from_the_leads_local_date() -> None:
    """Step 1 at 19:00Z on Mon 7 Dec is already Tue 8 Dec 00:30 IST, so step 2 is Fri 11 Dec."""
    due = calendar.follow_up_due(utc(2026, 12, 7, 19, 0), 2, KOLKATA, START)
    assert due == utc(2026, 12, 11, 3, 30)


def test_follow_up_dates_follow_the_daylight_saving_shift() -> None:
    """Step 1 on Fri 6 Mar 2026 (EST): step 2 is Mon 9 Mar and step 3 Fri 13 Mar, both 13:00Z."""
    sent = utc(2026, 3, 6, 15, 0)
    assert calendar.follow_up_due(sent, 2, NEW_YORK, START) == utc(2026, 3, 9, 13, 0)
    assert calendar.follow_up_due(sent, 3, NEW_YORK, START) == utc(2026, 3, 13, 13, 0)


def test_a_window_start_inside_a_gap_gives_the_first_instant_that_exists() -> None:
    """Due on Fri 27 Mar 2026 in Israel with a 02:30 start (skipped): due at 00:00Z."""
    sent = utc(2026, 3, 24, 8, 0)  # Tuesday; +3 calendar days is that Friday
    assert calendar.follow_up_due(sent, 2, JERUSALEM, time(2, 30)) == utc(2026, 3, 27, 0, 0)


@pytest.mark.parametrize("step", [0, 1, 4])
def test_only_steps_two_and_three_have_a_due_date(step: int) -> None:
    """Step 1 is sent when planned and there is no step 4, so those raise ValueError."""
    with pytest.raises(ValueError):
        calendar.follow_up_due(utc(2026, 12, 7, 5, 0), step, KOLKATA, START)


def test_follow_up_due_refuses_a_naive_datetime() -> None:
    """A naive send time raises ValueError."""
    with pytest.raises(ValueError):
        calendar.follow_up_due(datetime(2026, 12, 7, 10, 0), 2, KOLKATA, START)
