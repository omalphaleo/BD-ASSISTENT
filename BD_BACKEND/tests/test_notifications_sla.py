"""Tests of the reply follow-up deadline and the hourly SLA reminders (M6-B3, D-032, D-105).

Needed because an unanswered reply must be reminded exactly once per interval, only inside
business hours, and never after it is handled. The date maths are pure functions tested with
fixed instants (weekend, after hours, daylight saving); the sweep is tested on real PostgreSQL
with a shifted test clock and a recording mailer, so nothing leaves the machine. The default zone
is Asia/Kolkata (UTC+5:30, no daylight saving): business hours 09:00-17:00 local are
03:30-11:30 UTC.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from factories.campaigns import make_campaign
from factories.common import next_number
from factories.core import make_user
from factories.leads import make_person
from factories.mail import make_inbound_message, make_mail_thread, make_reply_classification
from factories.notifications import make_notification, make_sla_reminder
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.models import Setting, User
from app.mail.models import InboundMessage, ReplyCategory, ReplyClassification
from app.notifications import sla_tasks
from app.notifications.email_delivery import NotificationEmail, email_notification
from app.notifications.models import Notification, NotificationType, SlaReminder
from app.notifications.sla import (
    DEFAULT_SLA_INTERVAL_MINUTES,
    SAFETY_NET_DAYS,
    SLA_CLOSE_KEY,
    SLA_INTERVAL_KEY,
    compute_due_at,
    in_reminder_window,
    read_sla_settings,
    sla_sweep,
    start_sla,
)
from app.worker import app as worker_app

KOLKATA = ZoneInfo("Asia/Kolkata")
NEW_YORK = ZoneInfo("America/New_York")
CLOSE = time(17, 0)
# A Wednesday, 15:30 in Kolkata: inside business hours.
WEDNESDAY_IN_HOURS = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)


class _RecordingMailer:
    """Stands in for the real alert channel: remembers every email it was handed."""

    def __init__(self) -> None:
        self.sent: list[NotificationEmail] = []

    def send(self, email: NotificationEmail) -> None:
        self.sent.append(email)


@pytest.fixture
def at() -> Iterator[object]:
    """Return set(moment) that makes core.clock.now() read `moment`; the shift is removed after."""

    def set_now(moment: datetime) -> None:
        clock.set_offset(moment - clock.real_now())

    yield set_now
    clock.reset_offset()


def _reply(
    db: Session,
    category: ReplyCategory = ReplyCategory.INTERESTED,
    *,
    owner: User | None = None,
    lead_owner: User | None = None,
    **inbound_fields: object,
) -> InboundMessage:
    """A classified reply in a campaign owned by `owner` about a lead owned by `lead_owner`."""
    campaign = make_campaign(db, name=f"Q1 Outreach {next_number()}", owner=owner)
    person = make_person(db, owner_id=lead_owner.id if lead_owner else None)
    thread = make_mail_thread(db, person=person, campaign=campaign)
    inbound = make_inbound_message(db, thread=thread, **inbound_fields)
    make_reply_classification(db, inbound=inbound, category=category)
    return inbound


def _clock_of(db: Session, inbound: InboundMessage) -> SlaReminder | None:
    return db.scalar(select(SlaReminder).where(SlaReminder.inbound_message_id == inbound.id))


def _reminders(db: Session, inbound: InboundMessage) -> list[Notification]:
    return list(
        db.scalars(
            select(Notification).where(
                Notification.inbound_message_id == inbound.id,
                Notification.type == NotificationType.SLA_REMINDER,
            )
        )
    )


def _overdue_clock(db: Session, inbound: InboundMessage, owner: User, **fields: object) -> None:
    """An open clock whose deadline passed an hour before the test's 'now'."""
    make_sla_reminder(
        db,
        inbound=inbound,
        user=owner,
        due_at=WEDNESDAY_IN_HOURS - timedelta(hours=1),
        **fields,
    )


# ---------------------------------------------------------------- due date (pure functions)


def test_a_reply_before_close_is_due_at_close_the_same_day() -> None:
    """Wednesday 10:00 Kolkata: due Wednesday 17:00 Kolkata (11:30 UTC)."""
    received = datetime(2026, 12, 16, 4, 30, tzinfo=UTC)

    assert compute_due_at(received, KOLKATA, CLOSE) == datetime(2026, 12, 16, 11, 30, tzinfo=UTC)


def test_a_reply_after_close_is_due_at_close_the_next_business_day() -> None:
    """Wednesday 17:30 Kolkata: due Thursday 17:00."""
    received = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

    assert compute_due_at(received, KOLKATA, CLOSE) == datetime(2026, 12, 17, 11, 30, tzinfo=UTC)


def test_a_reply_exactly_at_close_counts_as_after_close() -> None:
    """17:00 sharp is already late (close is exclusive): due the next business day."""
    received = datetime(2026, 12, 16, 11, 30, tzinfo=UTC)

    assert compute_due_at(received, KOLKATA, CLOSE) == datetime(2026, 12, 17, 11, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    "received",
    [
        datetime(2026, 12, 18, 12, 0, tzinfo=UTC),  # Friday after close
        datetime(2026, 12, 19, 5, 0, tzinfo=UTC),  # Saturday morning
        datetime(2026, 12, 20, 5, 0, tzinfo=UTC),  # Sunday morning
    ],
)
def test_friday_evening_and_weekend_replies_are_due_on_monday(received: datetime) -> None:
    """Late Friday and weekend replies roll to Monday 17:00 Kolkata (decision 3)."""
    assert compute_due_at(received, KOLKATA, CLOSE) == datetime(2026, 12, 21, 11, 30, tzinfo=UTC)


def test_the_deadline_follows_daylight_saving_in_spring() -> None:
    """Friday evening before the US spring change: Monday 17:00 is EDT (21:00 UTC), not EST."""
    received = datetime(2027, 3, 12, 23, 0, tzinfo=UTC)  # Friday 18:00 EST

    assert compute_due_at(received, NEW_YORK, CLOSE) == datetime(2027, 3, 15, 21, 0, tzinfo=UTC)


def test_the_deadline_follows_daylight_saving_in_autumn() -> None:
    """Friday evening before the US autumn change: Monday 17:00 is EST (22:00 UTC)."""
    received = datetime(2026, 10, 30, 22, 0, tzinfo=UTC)  # Friday 18:00 EDT

    assert compute_due_at(received, NEW_YORK, CLOSE) == datetime(2026, 11, 2, 22, 0, tzinfo=UTC)


def test_the_reminder_window_is_business_days_from_start_to_close() -> None:
    """Start is included, close is excluded, and weekends are never inside."""
    start = time(9, 0)

    def inside(moment: datetime) -> bool:
        return in_reminder_window(moment, KOLKATA, start, CLOSE)

    assert inside(datetime(2026, 12, 16, 3, 30, tzinfo=UTC))  # Wed 09:00 local
    assert not inside(datetime(2026, 12, 16, 3, 29, tzinfo=UTC))  # 08:59 local
    assert inside(datetime(2026, 12, 16, 11, 29, tzinfo=UTC))  # 16:59 local
    assert not inside(datetime(2026, 12, 16, 11, 30, tzinfo=UTC))  # 17:00 local
    assert not inside(datetime(2026, 12, 19, 5, 0, tzinfo=UTC))  # Saturday


# ---------------------------------------------------------------- settings


def test_sla_settings_default_when_no_row_exists(db_session: Session) -> None:
    """Nothing saved: close 17:00 and a 60-minute interval."""
    settings = read_sla_settings(db_session)

    assert settings.close == CLOSE
    assert settings.interval == timedelta(minutes=DEFAULT_SLA_INTERVAL_MINUTES)


def test_sla_settings_use_saved_values(db_session: Session) -> None:
    """Saved close and interval replace the defaults."""
    db_session.add_all(
        [Setting(key=SLA_CLOSE_KEY, value="18:30"), Setting(key=SLA_INTERVAL_KEY, value=120)]
    )
    db_session.flush()

    settings = read_sla_settings(db_session)

    assert settings.close == time(18, 30)
    assert settings.interval == timedelta(minutes=120)


@pytest.mark.parametrize(
    ("close", "interval"),
    [("25:00", 30), ("late", True), (1700, "60"), (None, 100000)],
)
def test_unusable_sla_settings_read_as_the_defaults(
    db_session: Session, close: object, interval: object
) -> None:
    """A bad edit (not HH:MM, below 60, above a day, wrong type) never stops the reminders."""
    db_session.add_all(
        [Setting(key=SLA_CLOSE_KEY, value=close), Setting(key=SLA_INTERVAL_KEY, value=interval)]
    )
    db_session.flush()

    settings = read_sla_settings(db_session)

    assert settings.close == CLOSE
    assert settings.interval == timedelta(minutes=DEFAULT_SLA_INTERVAL_MINUTES)


# ---------------------------------------------------------------- start_sla


def test_start_sla_opens_a_clock_for_the_campaign_owner(db_session: Session) -> None:
    """An interested reply gets one clock for the owner, due per the deadline rule."""
    owner = make_user(db_session)
    received = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)  # Friday after close
    inbound = _reply(db_session, owner=owner, received_at=received)

    assert start_sla(db_session, inbound.id) is True

    clock_row = _clock_of(db_session, inbound)
    assert clock_row is not None
    assert clock_row.user_id == owner.id
    assert clock_row.due_at == datetime(2026, 12, 21, 11, 30, tzinfo=UTC)
    assert (clock_row.reminder_count, clock_row.handled_at) == (0, None)


def test_start_sla_twice_creates_one_clock(db_session: Session) -> None:
    """A retried notify job does not add a second clock."""
    inbound = _reply(db_session, owner=make_user(db_session))

    assert start_sla(db_session, inbound.id) is True
    assert start_sla(db_session, inbound.id) is False
    assert len(list(db_session.scalars(select(SlaReminder)))) == 1


@pytest.mark.parametrize("category", [ReplyCategory.UNCLEAR, ReplyCategory.UNSUBSCRIBE])
def test_actionable_categories_start_a_clock(db_session: Session, category: ReplyCategory) -> None:
    """Unclear and unsubscribe replies need a follow-up too (only out-of-office is quiet)."""
    inbound = _reply(db_session, category, owner=make_user(db_session))

    assert start_sla(db_session, inbound.id) is True


def test_out_of_office_starts_no_clock(db_session: Session) -> None:
    """Out-of-office is on the timeline only (M6 decision 4)."""
    inbound = _reply(db_session, ReplyCategory.OUT_OF_OFFICE, owner=make_user(db_session))

    assert start_sla(db_session, inbound.id) is False
    assert _clock_of(db_session, inbound) is None


def test_an_already_handled_reply_starts_no_clock(db_session: Session) -> None:
    """A reply handled before the job ran needs no reminder."""
    inbound = _reply(db_session, owner=make_user(db_session))
    db_session.scalar(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == inbound.id)
    ).handled_at = clock.now()
    db_session.flush()

    assert start_sla(db_session, inbound.id) is False


def test_a_missing_reply_or_classification_starts_no_clock(db_session: Session) -> None:
    """Nothing stored (for example after erase-person) means nothing to remind about."""
    unclassified = make_inbound_message(db_session)

    assert start_sla(db_session, unclassified.id) is False
    assert start_sla(db_session, make_user(db_session).id) is False  # an id that is no reply


def test_an_inactive_owner_falls_back_to_the_lead_owner(db_session: Session) -> None:
    """Decision 4: the lead owner is reminded when the campaign owner is inactive."""
    owner = make_user(db_session, is_active=False)
    lead_owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner, lead_owner=lead_owner)

    assert start_sla(db_session, inbound.id) is True
    assert _clock_of(db_session, inbound).user_id == lead_owner.id


def test_no_active_owner_starts_no_clock(db_session: Session) -> None:
    """Nobody active to remind: no clock."""
    inbound = _reply(db_session, owner=make_user(db_session, is_active=False))

    assert start_sla(db_session, inbound.id) is False


# ---------------------------------------------------------------- sweep


def test_an_overdue_reply_inside_business_hours_is_reminded_and_emailed_once(
    db_session: Session, at
) -> None:
    """First reminder: bell alert with a deep link, no lead data, and one email copy."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)
    _overdue_clock(db_session, inbound, owner)
    mailer = _RecordingMailer()

    result = sla_sweep(db_session, mailer)

    assert (result.reminded, result.emailed) == (1, 1)
    (alert,) = _reminders(db_session, inbound)
    assert alert.user_id == owner.id
    assert alert.link == f"/replies/{inbound.id}"
    assert alert.title.startswith("Reply still waiting for follow-up in campaign Q1 Outreach")
    assert inbound.from_address not in alert.title
    assert alert.emailed_at is not None
    assert len(mailer.sent) == 1
    clock_row = _clock_of(db_session, inbound)
    assert clock_row.reminder_count == 1
    assert clock_row.last_reminded_at is not None


def test_a_second_sweep_in_the_same_hour_sends_nothing(db_session: Session, at) -> None:
    """The gap check makes a rerun (retry or overlap) harmless."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)
    _overdue_clock(db_session, inbound, owner)

    assert sla_sweep(db_session, _RecordingMailer()).reminded == 1
    assert sla_sweep(db_session, _RecordingMailer()).reminded == 0
    assert len(_reminders(db_session, inbound)) == 1


def test_the_next_hourly_sweep_reminds_again_but_does_not_email_again(
    db_session: Session, at
) -> None:
    """One hour (minus seconds of cron drift) later: a second in-app reminder, no email."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)
    _overdue_clock(db_session, inbound, owner)
    mailer = _RecordingMailer()
    sla_sweep(db_session, mailer)

    at(WEDNESDAY_IN_HOURS + timedelta(hours=1) - timedelta(seconds=3))
    result = sla_sweep(db_session, mailer)

    assert (result.reminded, result.emailed) == (1, 0)
    assert len(_reminders(db_session, inbound)) == 2
    assert len(mailer.sent) == 1
    assert _clock_of(db_session, inbound).reminder_count == 2


def test_a_reminder_inside_the_gap_is_not_repeated(db_session: Session, at) -> None:
    """Reminded 30 minutes ago: too soon for another."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)
    _overdue_clock(
        db_session,
        inbound,
        owner,
        last_reminded_at=WEDNESDAY_IN_HOURS - timedelta(minutes=30),
        reminder_count=1,
    )

    assert sla_sweep(db_session, _RecordingMailer()).reminded == 0


def test_a_reply_not_yet_due_is_not_reminded(db_session: Session, at) -> None:
    """Before the deadline there is no reminder."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)
    make_sla_reminder(
        db_session, inbound=inbound, user=owner, due_at=WEDNESDAY_IN_HOURS + timedelta(hours=1)
    )

    assert sla_sweep(db_session, _RecordingMailer()).reminded == 0


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2026, 12, 16, 12, 0, tzinfo=UTC),  # Wednesday 17:30 Kolkata: after close
        datetime(2026, 12, 16, 2, 0, tzinfo=UTC),  # Wednesday 07:30 Kolkata: before the window
        datetime(2026, 12, 19, 6, 0, tzinfo=UTC),  # Saturday
    ],
)
def test_no_reminder_is_sent_outside_business_hours(
    db_session: Session, at, moment: datetime
) -> None:
    """Nights and weekends are quiet (decision 7), and nothing piles up for Monday."""
    at(moment)
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)
    make_sla_reminder(db_session, inbound=inbound, user=owner, due_at=moment - timedelta(days=1))

    assert sla_sweep(db_session, _RecordingMailer()).reminded == 0
    assert _reminders(db_session, inbound) == []


def test_a_handled_reply_stops_the_reminders(db_session: Session, at) -> None:
    """Marking the reply handled (classification) stops reminders and closes the clock."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)
    _overdue_clock(db_session, inbound, owner)
    handled_at = WEDNESDAY_IN_HOURS - timedelta(minutes=5)
    db_session.scalar(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == inbound.id)
    ).handled_at = handled_at
    db_session.flush()

    result = sla_sweep(db_session, _RecordingMailer())

    assert (result.closed, result.reminded) == (1, 0)
    assert _clock_of(db_session, inbound).handled_at == handled_at
    assert _reminders(db_session, inbound) == []


def test_a_reply_relabelled_out_of_office_closes_its_clock(db_session: Session, at) -> None:
    """A relabel to out-of-office means no follow-up is needed: no reminder, clock closed."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    inbound = _reply(db_session, ReplyCategory.OUT_OF_OFFICE, owner=owner)
    _overdue_clock(db_session, inbound, owner)

    result = sla_sweep(db_session, _RecordingMailer())

    assert result.reminded == 0
    assert _clock_of(db_session, inbound).handled_at is not None
    assert _reminders(db_session, inbound) == []


def test_an_inactive_user_is_not_reminded(db_session: Session, at) -> None:
    """A deactivated owner gets nothing; the clock stays open."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session, is_active=False)
    inbound = _reply(db_session, owner=owner)
    _overdue_clock(db_session, inbound, owner)

    assert sla_sweep(db_session, _RecordingMailer()).reminded == 0
    assert _clock_of(db_session, inbound).handled_at is None


def test_the_sweep_opens_a_missing_clock_for_a_recent_reply(db_session: Session, at) -> None:
    """Safety net (decision 1): a reply the notify job missed gets its clock from the sweep."""
    at(WEDNESDAY_IN_HOURS)
    inbound = _reply(
        db_session,
        owner=make_user(db_session),
        received_at=WEDNESDAY_IN_HOURS - timedelta(days=2),
    )

    result = sla_sweep(db_session, _RecordingMailer())

    assert result.opened == 1
    assert _clock_of(db_session, inbound) is not None
    # Received two days ago, so it was already overdue and is reminded in the same pass.
    assert result.reminded == 1


def test_the_safety_net_skips_old_and_quiet_replies(db_session: Session, at) -> None:
    """Replies older than 30 days, out-of-office and handled replies get no new clock."""
    at(WEDNESDAY_IN_HOURS)
    owner = make_user(db_session)
    old = _reply(
        db_session,
        owner=owner,
        received_at=WEDNESDAY_IN_HOURS - timedelta(days=SAFETY_NET_DAYS + 1),
    )
    quiet = _reply(db_session, ReplyCategory.OUT_OF_OFFICE, owner=owner)

    result = sla_sweep(db_session, _RecordingMailer())

    assert result.opened == 0
    assert _clock_of(db_session, old) is None
    assert _clock_of(db_session, quiet) is None


# ---------------------------------------------------------------- task wiring


def test_the_sweep_is_registered_as_an_hourly_periodic_job() -> None:
    """The worker runs `notifications.sla_reminders` once an hour (cron on the hour)."""
    periodic = {
        key[0]: task.cron for key, task in worker_app.periodic_registry.periodic_tasks.items()
    }

    assert sla_tasks.SLA_REMINDERS_TASK_NAME == "notifications.sla_reminders"
    assert periodic["notifications.sla_reminders"] == "0 * * * *"
    assert "notifications.sla_reminders" in worker_app.tasks


def test_an_sla_reminder_is_an_emailable_alert_type(db_session: Session) -> None:
    """SLA reminders are emailable (the sweep only asks for a reply's first one)."""
    alert = make_notification(db_session, type=NotificationType.SLA_REMINDER)
    mailer = _RecordingMailer()

    assert email_notification(db_session, alert, mailer) is True
    assert len(mailer.sent) == 1
