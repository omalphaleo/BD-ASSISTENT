"""Tests of `exclude_message_id` in enforce_limits (M5-A7 decision 2).

Needed because the send-time recheck judges a row that is already `scheduled` or `sending`, and
those statuses count toward the caps: without the exclusion the last message allowed by a cap
would count against itself and be deferred at the boundary. Each test builds a cap of exactly 1
and shows the row defers without the option and passes with it, while another message still
blocks it either way. Real PostgreSQL, synthetic data, a fixed clock value passed in.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from factories.outreach import make_counted_message, make_mailbox
from sqlalchemy.orm import Session

from app.core.models import Setting
from app.leads.models import Person
from app.outreach.contracts import DeferReason
from app.outreach.limits import enforce_limits
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.settings import read_sending_limits

IST = ZoneInfo("Asia/Kolkata")
# Wednesday 9 December 2026, 10:00 in Kolkata: inside the sending window.
NOW = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)


def _caps(db: Session, daily: int, hourly: int) -> None:
    """Save the mailbox caps (the hourly cap may not be above the daily cap)."""
    db.add(Setting(key="sending.mailbox_daily_cap", value=daily))
    db.add(Setting(key="sending.mailbox_hourly_cap", value=hourly))
    db.flush()


def _scheduled_row(db: Session, when: datetime) -> tuple[OutreachMessage, Person]:
    """A scheduled message that counts toward the caps of its own mailbox."""
    mailbox = make_mailbox(db)
    message = make_counted_message(
        db, mailbox=mailbox, when=when, status=OutreachMessageStatus.SCHEDULED
    )
    return message, db.get(Person, message.person_id)


def _verdict(db: Session, message: OutreachMessage, person: Person, **kwargs: object):  # noqa: ANN202
    """Run enforce_limits for the message at NOW in Kolkata."""
    return enforce_limits(db, message, person, read_sending_limits(db), IST, IST, NOW, **kwargs)


def test_a_row_counts_against_its_own_daily_cap_unless_it_is_excluded(db_session: Session) -> None:
    """Daily cap 1 with only this scheduled row: deferred without the option, allowed with it."""
    _caps(db_session, daily=1, hourly=1)
    message, person = _scheduled_row(db_session, NOW - timedelta(hours=2))

    assert _verdict(db_session, message, person).reason is DeferReason.DAILY_CAP
    assert _verdict(db_session, message, person, exclude_message_id=message.id).allowed


def test_a_row_counts_against_its_own_hourly_cap_unless_it_is_excluded(db_session: Session) -> None:
    """Hourly cap 1 (daily 5): a row slotted 10 minutes ago blocks itself only without it."""
    _caps(db_session, daily=5, hourly=1)
    message, person = _scheduled_row(db_session, NOW - timedelta(minutes=10))

    assert _verdict(db_session, message, person).reason is DeferReason.HOURLY_CAP
    assert _verdict(db_session, message, person, exclude_message_id=message.id).allowed


def test_excluding_a_row_does_not_hide_other_messages(db_session: Session) -> None:
    """With a second counted message on the mailbox, the cap still blocks the excluded row."""
    _caps(db_session, daily=1, hourly=1)
    message, person = _scheduled_row(db_session, NOW - timedelta(hours=2))
    make_counted_message(
        db_session,
        mailbox=db_session.get(Mailbox, message.mailbox_id),
        when=NOW - timedelta(hours=1),
    )

    verdict = _verdict(db_session, message, person, exclude_message_id=message.id)

    assert verdict.reason is DeferReason.DAILY_CAP
