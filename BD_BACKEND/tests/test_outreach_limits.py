"""Tests of enforce_limits: the window, the minimum gap and every cap, on real PostgreSQL (M5-A5).

Needed because the scheduler may only give a message a send slot when D-082 and D-083 allow it:
Monday to Friday 09:00 to 17:00 in the lead's zone, 2 business days between emails, 3 emails per
30 days, 2 people per company per day, 30 per mailbox per day and 8 per rolling hour. Each limit is
checked at its boundary, the first failing reason wins, and the wake-up time is exact. Data is
synthetic; the clock is passed in, so no test depends on the time it runs.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from factories.leads import make_company, make_lead_status_flag, make_person, make_touch
from factories.outreach import make_counted_message, make_mailbox, make_outreach_message
from sqlalchemy.orm import Session

from app.leads.models import Person
from app.outreach.contracts import DeferReason
from app.outreach.limits import ALLOWED, LimitVerdict, enforce_limits
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.settings import SendingLimits

IST = ZoneInfo("Asia/Kolkata")
LIMITS = SendingLimits(
    mailbox_daily_cap=30,
    mailbox_hourly_cap=8,
    person_contact_limit=3,
    min_gap_business_days=2,
    company_daily_cap=2,
    cooling_off_days=90,
    window_start="09:00",
    window_end="17:00",
)
# Tuesday 8 December 2026, 10:00 in Kolkata (UTC+5:30, no daylight saving): inside the window.
TUESDAY_10 = datetime(2026, 12, 8, 4, 30, tzinfo=UTC)
WEDNESDAY_9 = datetime(2026, 12, 9, 3, 30, tzinfo=UTC)  # the next window start in Kolkata


def _judge(
    db: Session,
    message: OutreachMessage,
    current: datetime = TUESDAY_10,
    limits: SendingLimits = LIMITS,
    zone: ZoneInfo = IST,
) -> LimitVerdict:
    """enforce_limits for the message's own person, with Kolkata as the default zone."""
    person = db.get(Person, message.person_id)
    return enforce_limits(db, message, person, limits, IST, zone, current)


def _planned(db: Session, mailbox: Mailbox | None = None) -> OutreachMessage:
    """A planned message for a new person, due now."""
    return make_outreach_message(db, mailbox=mailbox or make_mailbox(db))


# --- the sending window ---


def test_inside_the_window_nothing_blocks(db_session: Session) -> None:
    """A message at 10:00 on a Tuesday with no history is allowed and has no wake-up time."""
    assert _judge(db_session, _planned(db_session)) == ALLOWED


def test_before_the_window_waits_for_its_start(db_session: Session) -> None:
    """At 08:30 local the message is outside_window and wakes at 09:00 the same day."""
    verdict = _judge(db_session, _planned(db_session), TUESDAY_10 - timedelta(hours=1, minutes=30))
    assert verdict == LimitVerdict(DeferReason.OUTSIDE_WINDOW, TUESDAY_10 - timedelta(minutes=60))


def test_window_end_is_exclusive(db_session: Session) -> None:
    """At exactly 17:00 local the window is closed: wake-up is 09:00 the next business day."""
    verdict = _judge(db_session, _planned(db_session), TUESDAY_10 + timedelta(hours=7))
    assert verdict == LimitVerdict(DeferReason.OUTSIDE_WINDOW, WEDNESDAY_9)


def test_window_start_is_inclusive(db_session: Session) -> None:
    """At exactly 09:00 local the message is allowed."""
    assert _judge(db_session, _planned(db_session), TUESDAY_10 - timedelta(hours=1)) == ALLOWED


def test_weekend_waits_for_monday(db_session: Session) -> None:
    """On a Saturday the message wakes at 09:00 on Monday."""
    saturday = datetime(2026, 12, 5, 4, 30, tzinfo=UTC)
    monday_9 = datetime(2026, 12, 7, 3, 30, tzinfo=UTC)
    assert _judge(db_session, _planned(db_session), saturday) == LimitVerdict(
        DeferReason.OUTSIDE_WINDOW, monday_9
    )


def test_window_follows_the_leads_zone(db_session: Session) -> None:
    """10:00 in Kolkata is 23:30 the evening before in New York: outside that lead's window."""
    new_york = ZoneInfo("America/New_York")
    verdict = _judge(db_session, _planned(db_session), TUESDAY_10, zone=new_york)
    assert verdict.reason is DeferReason.OUTSIDE_WINDOW
    assert verdict.retry_at == datetime(2026, 12, 8, 14, 0, tzinfo=UTC)  # 09:00 in New York


# --- the minimum gap ---


def test_minimum_gap_waits_two_business_days(db_session: Session) -> None:
    """An email on Monday blocks Tuesday (min_gap) and wakes on Wednesday at 09:00."""
    message = _planned(db_session)
    make_touch(
        db_session,
        person=db_session.get(Person, message.person_id),
        occurred_at=TUESDAY_10 - timedelta(days=1),
    )
    assert _judge(db_session, message) == LimitVerdict(DeferReason.MIN_GAP, WEDNESDAY_9)


def test_minimum_gap_is_met_on_the_second_business_day(db_session: Session) -> None:
    """The same Monday email no longer blocks on Wednesday."""
    message = _planned(db_session)
    make_touch(
        db_session,
        person=db_session.get(Person, message.person_id),
        occurred_at=TUESDAY_10 - timedelta(days=1),
    )
    assert _judge(db_session, message, WEDNESDAY_9 + timedelta(hours=1)) == ALLOWED


def test_minimum_gap_skips_the_weekend(db_session: Session) -> None:
    """An email on Friday blocks Monday and is met on Tuesday (weekends are not business days)."""
    message = _planned(db_session)
    friday = datetime(2026, 12, 4, 4, 30, tzinfo=UTC)
    make_touch(db_session, person=db_session.get(Person, message.person_id), occurred_at=friday)
    monday = datetime(2026, 12, 7, 4, 30, tzinfo=UTC)
    assert _judge(db_session, message, monday).reason is DeferReason.MIN_GAP
    assert _judge(db_session, message, monday + timedelta(days=1)) == ALLOWED


def test_a_zero_day_gap_allows_the_same_day(db_session: Session) -> None:
    """With min_gap_business_days 0 an email earlier today does not block."""
    message = _planned(db_session)
    make_touch(
        db_session,
        person=db_session.get(Person, message.person_id),
        occurred_at=TUESDAY_10 - timedelta(hours=1),
    )
    assert _judge(db_session, message, limits=replace(LIMITS, min_gap_business_days=0)) == ALLOWED


# --- the contact limit ---


def _touches(db: Session, message: OutreachMessage, days_ago: list[int]) -> None:
    """Outbound email touches of the message's person, each `days` before TUESDAY_10."""
    person = db.get(Person, message.person_id)
    for days in days_ago:
        make_touch(db, person=person, occurred_at=TUESDAY_10 - timedelta(days=days))


def test_contact_limit_blocks_at_the_limit(db_session: Session) -> None:
    """Three emails in the last 30 days block the fourth: contact_limit, wake-up next day 09:00."""
    message = _planned(db_session)
    _touches(db_session, message, [5, 10, 20])
    assert _judge(db_session, message) == LimitVerdict(DeferReason.CONTACT_LIMIT, WEDNESDAY_9)


def test_contact_limit_allows_below_the_limit(db_session: Session) -> None:
    """Two emails in 30 days still leave room for the third email of a sequence."""
    message = _planned(db_session)
    _touches(db_session, message, [5, 20])
    assert _judge(db_session, message) == ALLOWED


def test_contact_limit_ignores_emails_older_than_the_window(db_session: Session) -> None:
    """An email 31 days ago no longer counts, so three older ones do not block."""
    message = _planned(db_session)
    _touches(db_session, message, [31, 40, 50])
    assert _judge(db_session, message) == ALLOWED


def test_contact_limit_uses_the_admin_setting(db_session: Session) -> None:
    """With person_contact_limit 2, two emails in 30 days block."""
    message = _planned(db_session)
    _touches(db_session, message, [5, 20])
    verdict = _judge(db_session, message, limits=replace(LIMITS, person_contact_limit=2))
    assert verdict.reason is DeferReason.CONTACT_LIMIT


def test_other_eligibility_reasons_are_left_to_the_send_time_recheck(db_session: Session) -> None:
    """A Qualified lead is still allowed here: only CONTACT_LIMIT is read (A7 cancels the rest)."""
    message = _planned(db_session)
    make_lead_status_flag(db_session, person=db_session.get(Person, message.person_id))
    assert _judge(db_session, message) == ALLOWED


# --- the company cap ---


def _company_message(
    db: Session, mailbox: Mailbox, company_id, when: datetime | None
) -> OutreachMessage:
    """A message of a new person of the company: sent at `when`, or planned when `when` is None."""
    person = make_person(db, company_id=company_id)
    if when is None:
        return make_counted_message(
            db,
            mailbox=mailbox,
            when=TUESDAY_10,
            person=person,
            status=OutreachMessageStatus.PLANNED,
            scheduled_for=None,
        )
    return make_counted_message(db, mailbox=mailbox, when=when, person=person)


def test_company_cap_blocks_the_third_person(db_session: Session) -> None:
    """Two people of the company already contacted today block a third: company_cap, next day."""
    company = make_company(db_session)
    mailbox = make_mailbox(db_session)
    _company_message(db_session, mailbox, company.id, TUESDAY_10 - timedelta(hours=1))
    _company_message(db_session, mailbox, company.id, TUESDAY_10 - timedelta(minutes=30))
    message = _company_message(db_session, mailbox, company.id, None)
    assert _judge(db_session, message) == LimitVerdict(DeferReason.COMPANY_CAP, WEDNESDAY_9)


def test_company_cap_allows_the_second_person(db_session: Session) -> None:
    """One person of the company contacted today leaves room for a second."""
    company = make_company(db_session)
    mailbox = make_mailbox(db_session)
    _company_message(db_session, mailbox, company.id, TUESDAY_10 - timedelta(hours=1))
    assert _judge(db_session, _company_message(db_session, mailbox, company.id, None)) == ALLOWED


def _named_message(
    db: Session, mailbox: Mailbox, company_id, first: str, last: str, when: datetime | None
) -> OutreachMessage:
    """Like `_company_message`, but for a person with the given name (two records can share it)."""
    person = make_person(db, company_id=company_id, first_name=first, last_name=last)
    if when is None:
        return make_counted_message(
            db,
            mailbox=mailbox,
            when=TUESDAY_10,
            person=person,
            status=OutreachMessageStatus.PLANNED,
            scheduled_for=None,
        )
    return make_counted_message(db, mailbox=mailbox, when=when, person=person)


def test_company_cap_counts_two_records_of_one_name_as_one_person(db_session: Session) -> None:
    """Alice Wong (two records) and Bob Lee are 2 people; Carol Kim is the 3rd and waits (T-354)."""
    company = make_company(db_session)
    mailbox = make_mailbox(db_session)
    _named_message(
        db_session, mailbox, company.id, "Alice", "Wong", TUESDAY_10 - timedelta(hours=3)
    )
    second_alice = _named_message(db_session, mailbox, company.id, "alice", "WONG", None)
    # One Alice is already counted: her twin record still passes the cap of 2.
    assert _judge(db_session, second_alice) == ALLOWED

    _named_message(db_session, mailbox, company.id, "Bob", "Lee", TUESDAY_10 - timedelta(hours=2))
    assert _judge(db_session, second_alice) == ALLOWED  # same person as an already counted one
    carol = _named_message(db_session, mailbox, company.id, "Carol", "Kim", None)
    assert _judge(db_session, carol) == LimitVerdict(DeferReason.COMPANY_CAP, WEDNESDAY_9)


def test_company_cap_lets_a_second_distinct_person_in_after_a_same_name_pair(
    db_session: Session,
) -> None:
    """Two records of Alice Wong sent today use one slot, so Bob Lee still fits under the cap."""
    company = make_company(db_session)
    mailbox = make_mailbox(db_session)
    for hours in (3, 2):
        _named_message(
            db_session, mailbox, company.id, "Alice", "Wong", TUESDAY_10 - timedelta(hours=hours)
        )
    bob = _named_message(db_session, mailbox, company.id, "Bob", "Lee", None)
    assert _judge(db_session, bob) == ALLOWED


def test_company_cap_lets_an_already_counted_person_through(db_session: Session) -> None:
    """A person contacted today adds nobody: their follow-up passes even at two people."""
    company = make_company(db_session)
    mailbox = make_mailbox(db_session)
    message = _company_message(db_session, mailbox, company.id, None)
    person = db_session.get(Person, message.person_id)
    make_counted_message(
        db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(hours=2), person=person
    )
    _company_message(db_session, mailbox, company.id, TUESDAY_10 - timedelta(hours=1))
    # Two people are counted today (this person and one other); the cap of 2 is full but they pass.
    assert _judge(db_session, message, limits=replace(LIMITS, min_gap_business_days=0)) == ALLOWED


def test_company_cap_counts_across_mailboxes(db_session: Session) -> None:
    """The cap is global: people contacted from another mailbox count too."""
    company = make_company(db_session)
    _company_message(
        db_session, make_mailbox(db_session), company.id, TUESDAY_10 - timedelta(hours=1)
    )
    _company_message(
        db_session, make_mailbox(db_session), company.id, TUESDAY_10 - timedelta(hours=2)
    )
    message = _company_message(db_session, make_mailbox(db_session), company.id, None)
    assert _judge(db_session, message).reason is DeferReason.COMPANY_CAP


def test_company_cap_ignores_yesterday_and_other_companies(db_session: Session) -> None:
    """Contacts of yesterday, and of other companies, do not count."""
    company = make_company(db_session)
    mailbox = make_mailbox(db_session)
    _company_message(db_session, mailbox, company.id, TUESDAY_10 - timedelta(days=1))
    _company_message(db_session, mailbox, company.id, TUESDAY_10 - timedelta(days=1, hours=1))
    other = make_company(db_session)
    _company_message(db_session, mailbox, other.id, TUESDAY_10 - timedelta(hours=1))
    _company_message(db_session, mailbox, other.id, TUESDAY_10 - timedelta(hours=2))
    assert _judge(db_session, _company_message(db_session, mailbox, company.id, None)) == ALLOWED


def test_a_lead_without_a_company_has_no_company_cap(db_session: Session) -> None:
    """A person with no company is never blocked by the company cap."""
    assert _judge(db_session, _planned(db_session)) == ALLOWED


# --- the daily cap ---


def test_daily_cap_blocks_at_the_cap(db_session: Session) -> None:
    """With a cap of 3, three emails today block the fourth: daily_cap, wake-up next day 09:00."""
    mailbox = make_mailbox(db_session)
    for minutes in (10, 20, 30):
        make_counted_message(
            db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(minutes=minutes)
        )
    verdict = _judge(
        db_session, _planned(db_session, mailbox), limits=replace(LIMITS, mailbox_daily_cap=3)
    )
    assert verdict == LimitVerdict(DeferReason.DAILY_CAP, WEDNESDAY_9)


def test_daily_cap_allows_below_the_cap(db_session: Session) -> None:
    """Two emails today leave room for a third when the cap is 3."""
    mailbox = make_mailbox(db_session)
    for minutes in (10, 20):
        make_counted_message(
            db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(minutes=minutes)
        )
    assert (
        _judge(
            db_session, _planned(db_session, mailbox), limits=replace(LIMITS, mailbox_daily_cap=3)
        )
        == ALLOWED
    )


def test_daily_cap_day_starts_at_local_midnight(db_session: Session) -> None:
    """The day is the default-zone calendar day: an email at 23:59 yesterday does not count."""
    mailbox = make_mailbox(db_session)
    midnight = datetime(2026, 12, 7, 18, 30, tzinfo=UTC)  # 00:00 on Tuesday in Kolkata
    make_counted_message(db_session, mailbox=mailbox, when=midnight - timedelta(minutes=1))
    limits = replace(LIMITS, mailbox_daily_cap=1)
    assert _judge(db_session, _planned(db_session, mailbox), limits=limits) == ALLOWED
    make_counted_message(
        db_session, mailbox=mailbox, when=midnight
    )  # exactly midnight counts today
    assert (
        _judge(db_session, _planned(db_session, mailbox), limits=limits).reason
        is DeferReason.DAILY_CAP
    )


def test_daily_cap_is_per_mailbox(db_session: Session) -> None:
    """Emails from another mailbox do not count against this mailbox's cap."""
    other = make_mailbox(db_session)
    make_counted_message(db_session, mailbox=other, when=TUESDAY_10 - timedelta(minutes=10))
    limits = replace(LIMITS, mailbox_daily_cap=1)
    assert _judge(db_session, _planned(db_session), limits=limits) == ALLOWED


def test_only_sent_and_scheduled_messages_count(db_session: Session) -> None:
    """Planned, deferred, held, cancelled and failed rows never went out, so they do not count."""
    mailbox = make_mailbox(db_session)
    when = TUESDAY_10 - timedelta(minutes=10)
    make_counted_message(
        db_session, mailbox=mailbox, when=when, status=OutreachMessageStatus.PLANNED
    )
    make_counted_message(db_session, mailbox=mailbox, when=when, status=OutreachMessageStatus.HELD)
    make_counted_message(
        db_session, mailbox=mailbox, when=when, status=OutreachMessageStatus.CANCELLED
    )
    make_counted_message(
        db_session,
        mailbox=mailbox,
        when=when,
        status=OutreachMessageStatus.DEFERRED,
        defer_reason="daily_cap",
    )
    make_counted_message(
        db_session, mailbox=mailbox, when=when, status=OutreachMessageStatus.FAILED, attempts=1
    )
    limits = replace(LIMITS, mailbox_daily_cap=1)
    assert _judge(db_session, _planned(db_session, mailbox), limits=limits) == ALLOWED
    make_counted_message(
        db_session, mailbox=mailbox, when=when, status=OutreachMessageStatus.SCHEDULED
    )
    assert (
        _judge(db_session, _planned(db_session, mailbox), limits=limits).reason
        is DeferReason.DAILY_CAP
    )


# --- the hourly cap ---


def test_hourly_cap_blocks_and_wakes_when_the_oldest_leaves(db_session: Session) -> None:
    """With a cap of 2, two emails in the last hour block; wake-up is when the oldest leaves it."""
    mailbox = make_mailbox(db_session)
    oldest = TUESDAY_10 - timedelta(minutes=40)
    make_counted_message(db_session, mailbox=mailbox, when=oldest)
    make_counted_message(db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(minutes=5))
    verdict = _judge(
        db_session, _planned(db_session, mailbox), limits=replace(LIMITS, mailbox_hourly_cap=2)
    )
    assert verdict == LimitVerdict(DeferReason.HOURLY_CAP, oldest + timedelta(hours=1))


def test_hourly_cap_is_a_rolling_hour(db_session: Session) -> None:
    """An email exactly 60 minutes ago no longer counts; one 59 minutes ago still does."""
    mailbox = make_mailbox(db_session)
    limits = replace(LIMITS, mailbox_hourly_cap=1)
    make_counted_message(db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(minutes=60))
    assert _judge(db_session, _planned(db_session, mailbox), limits=limits) == ALLOWED
    make_counted_message(db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(minutes=59))
    assert (
        _judge(db_session, _planned(db_session, mailbox), limits=limits).reason
        is DeferReason.HOURLY_CAP
    )


def test_hourly_cap_wakes_for_the_oldest_that_frees_a_place(db_session: Session) -> None:
    """With three counted and a cap of 2, two must leave: wake-up follows the second oldest."""
    mailbox = make_mailbox(db_session)
    times = [TUESDAY_10 - timedelta(minutes=minutes) for minutes in (50, 30, 10)]
    for moment in times:
        make_counted_message(db_session, mailbox=mailbox, when=moment)
    verdict = _judge(
        db_session, _planned(db_session, mailbox), limits=replace(LIMITS, mailbox_hourly_cap=2)
    )
    assert verdict.retry_at == times[1] + timedelta(hours=1)


# --- order of reasons ---


def test_the_first_failing_reason_wins(db_session: Session) -> None:
    """Outside the window beats everything; min_gap beats the contact limit and the caps."""
    mailbox = make_mailbox(db_session)
    make_counted_message(db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(minutes=10))
    message = _planned(db_session, mailbox)
    limits = replace(LIMITS, mailbox_daily_cap=1, mailbox_hourly_cap=1)
    person = db_session.get(Person, message.person_id)
    for days in (1, 10, 20):
        make_touch(db_session, person=person, occurred_at=TUESDAY_10 - timedelta(days=days))
    assert (
        _judge(db_session, message, TUESDAY_10 + timedelta(hours=8), limits).reason
        is DeferReason.OUTSIDE_WINDOW
    )
    assert _judge(db_session, message, limits=limits).reason is DeferReason.MIN_GAP


def test_daily_cap_is_reported_before_the_hourly_cap(db_session: Session) -> None:
    """When both caps are full the message shows daily_cap."""
    mailbox = make_mailbox(db_session)
    make_counted_message(db_session, mailbox=mailbox, when=TUESDAY_10 - timedelta(minutes=10))
    limits = replace(LIMITS, mailbox_daily_cap=1, mailbox_hourly_cap=1)
    assert (
        _judge(db_session, _planned(db_session, mailbox), limits=limits).reason
        is DeferReason.DAILY_CAP
    )
