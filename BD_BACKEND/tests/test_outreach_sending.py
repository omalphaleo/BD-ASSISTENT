"""Tests of the send pipeline on a real PostgreSQL (M5-A7).

Needed because `send_message` is where every promise of D-082, D-083 and D-097 is kept or broken:
a due message is claimed once, rechecked right before sending (pause, mailbox, opt-out, reply,
invalid address, cooling-off for a new campaign only, the limits with the row itself not counted),
delivered to the mock Outbox, and recorded (attempt, outbound touch, last_contacted_at). A failed
step retries at 30 minutes, 4 hours and 20 hours, then stops the sequence and alerts the rep; a
campaign completes when nothing is left to send. Data is synthetic; the clock is set with
`freeze_clock_at`, and the real sender is never involved (the mock stores a copy, no network).
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from factories.compliance import make_opt_out
from factories.outreach import (
    freeze_clock_at,
    make_counted_message,
    make_startable_campaign,
    start_campaign_at,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignStatus, EmailDraft
from app.content.models import EmailStructureStep
from app.core import clock
from app.core.models import Setting
from app.leads.models import Person, PersonEmail, Touch, TouchDirection
from app.mail.models import OutboxMessage
from app.notifications.models import Notification, NotificationType
from app.outreach import sending
from app.outreach.contracts import SendOutcome
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus, SendAttempt
from app.outreach.retries import EMAIL_NOT_READY, RETRY_DELAYS
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import send_message

# Wednesday 9 December 2026, 10:00 in Kolkata (UTC+5:30): inside the sending window.
WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)
# Business day 3 after that Wednesday is Monday 14 December; 10:00 Kolkata again.
MONDAY_10 = datetime(2026, 12, 14, 4, 30, tzinfo=UTC)
FIRST, SECOND, THIRD = (
    EmailStructureStep.FIRST_EMAIL,
    EmailStructureStep.FOLLOW_UP_1,
    EmailStructureStep.FOLLOW_UP_2,
)
Status = OutreachMessageStatus
WORKER = "test-worker"


@pytest.fixture(autouse=True)
def _real_clock() -> Iterator[None]:
    """Give every test the real clock back afterwards (freeze_clock_at shifts it)."""
    yield
    clock.reset_offset()


def _scheduled(db: Session) -> tuple[Campaign, dict[EmailStructureStep, OutreachMessage]]:
    """A running one-lead campaign whose first email the tick has scheduled, at WEDNESDAY_10."""
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db)
    start_campaign_at(db, campaign, WEDNESDAY_10)  # first email is planned 5 minutes after Start
    scheduler_tick(db)
    return campaign, _by_step(db, campaign)


def _by_step(db: Session, campaign: Campaign) -> dict[EmailStructureStep, OutreachMessage]:
    """The rows of a one-lead campaign by step."""
    return {
        db.get(EmailDraft, message.draft_id).step: message
        for message in db.scalars(
            select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
        )
    }


def _person(db: Session, message: OutreachMessage) -> Person:
    """The recipient of a queue row."""
    return db.get(Person, message.person_id)


def _set_caps_to_one(db: Session) -> None:
    """Daily and hourly mailbox caps of 1 (an hourly cap above the daily one is not accepted)."""
    for key in ("sending.mailbox_daily_cap", "sending.mailbox_hourly_cap"):
        db.add(Setting(key=key, value=1))
    db.flush()


def _copies(db: Session) -> int:
    """How many Outbox copies exist."""
    return db.scalar(select(func.count()).select_from(OutboxMessage)) or 0


def test_a_scheduled_first_email_is_sent_and_recorded(db_session: Session) -> None:
    """Sending step 1: row sent, one Outbox copy, outbound touch, last_contacted_at, one attempt."""
    campaign, rows = _scheduled(db_session)
    first = rows[FIRST]

    run = send_message(db_session, first.id, WORKER)

    assert (run.claimed, run.outcome) == (True, SendOutcome.SENT)
    assert first.status is Status.SENT
    assert first.sent_at is not None
    assert (first.claimed_by, first.claimed_at) == (None, None)
    assert _copies(db_session) == 1
    touch = db_session.scalars(select(Touch).where(Touch.outreach_message_id == first.id)).one()
    assert touch.direction is TouchDirection.OUTBOUND
    assert touch.occurred_at == first.sent_at
    assert touch.rep_id == campaign.owner_id
    assert touch.campaign_id == campaign.id
    assert _person(db_session, first).last_contacted_at == first.sent_at
    attempt = db_session.scalars(
        select(SendAttempt).where(SendAttempt.message_id == first.id)
    ).one()
    assert (attempt.attempt_number, attempt.error_class) == (1, None)
    assert campaign.status is CampaignStatus.RUNNING  # steps 2 and 3 are still waiting


def test_a_second_call_for_the_same_row_does_nothing(db_session: Session) -> None:
    """Calling send_message again: nothing is claimed, so one touch and one copy only."""
    _, rows = _scheduled(db_session)
    send_message(db_session, rows[FIRST].id, WORKER)

    again = send_message(db_session, rows[FIRST].id, "other-worker")

    assert again.claimed is False
    assert _copies(db_session) == 1
    assert db_session.scalar(select(func.count()).select_from(Touch)) == 1


def test_a_row_that_is_not_scheduled_or_not_due_is_not_claimed(db_session: Session) -> None:
    """A planned row, and a scheduled row whose slot is in the future, are left alone."""
    _, rows = _scheduled(db_session)

    assert send_message(db_session, rows[SECOND].id, WORKER).claimed is False  # planned
    rows[FIRST].scheduled_for = clock.now() + timedelta(hours=1)
    db_session.flush()
    assert send_message(db_session, rows[FIRST].id, WORKER).claimed is False  # not due yet
    assert rows[FIRST].status is Status.SCHEDULED
    assert _copies(db_session) == 0


def test_a_paused_campaign_puts_the_row_back_on_hold(db_session: Session) -> None:
    """A pause that lands after the tick: the row goes to held with no slot, nothing is sent."""
    campaign, rows = _scheduled(db_session)
    campaign.status = CampaignStatus.PAUSED
    db_session.flush()

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert (run.claimed, run.outcome) == (True, None)
    assert rows[FIRST].status is Status.HELD
    assert rows[FIRST].scheduled_for is None
    assert (rows[FIRST].claimed_by, _copies(db_session)) == (None, 0)


def test_a_deactivated_mailbox_puts_the_row_on_hold(db_session: Session) -> None:
    """M5-A7 6a: an inactive mailbox holds the row (not cancelled, not retried)."""
    _, rows = _scheduled(db_session)
    db_session.get(Mailbox, rows[FIRST].mailbox_id).is_active = False
    db_session.flush()

    send_message(db_session, rows[FIRST].id, WORKER)

    assert rows[FIRST].status is Status.HELD
    assert _copies(db_session) == 0


def test_a_campaign_that_is_not_running_cancels_the_row(db_session: Session) -> None:
    """A completed campaign with a stray scheduled row: the row is cancelled, nothing is sent."""
    campaign, rows = _scheduled(db_session)
    campaign.status = CampaignStatus.COMPLETED
    db_session.flush()

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.CANCELLED
    assert {row.status for row in rows.values()} == {Status.CANCELLED}
    assert _copies(db_session) == 0


def test_an_opt_out_cancels_every_step_and_completes_the_campaign(db_session: Session) -> None:
    """Opt-out after scheduling: all three steps cancelled (D-011, D-082); campaign completed."""
    campaign, rows = _scheduled(db_session)
    address = db_session.get(PersonEmail, rows[FIRST].person_email_id)
    make_opt_out(db_session, email_normalized=address.normalized_address)

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.CANCELLED
    assert {row.status for row in rows.values()} == {Status.CANCELLED}
    assert _copies(db_session) == 0
    assert campaign.status is CampaignStatus.COMPLETED


def test_cancel_remaining_steps_keeps_the_sent_row_and_cancels_the_open_ones(
    db_session: Session,
) -> None:
    """M6-A5: after a reply, the sent step stays `sent` and only the later steps are cancelled."""
    _, rows = _scheduled(db_session)
    rows[FIRST].status = Status.SENT
    rows[FIRST].sent_at = rows[FIRST].scheduled_for  # a sent row always carries its send time
    db_session.flush()

    sending.cancel_remaining_steps(db_session, rows[FIRST])

    assert rows[FIRST].status is Status.SENT
    assert rows[SECOND].status is Status.CANCELLED
    assert rows[THIRD].status is Status.CANCELLED


def test_an_opt_out_on_another_address_of_the_person_also_cancels(db_session: Session) -> None:
    """M5-A7 decision 5: an opt-out on any address of the person stops the sequence."""
    from factories.leads import make_person_email

    _, rows = _scheduled(db_session)
    other = make_person_email(db_session, person=_person(db_session, rows[FIRST]))
    make_opt_out(db_session, email_normalized=other.normalized_address)

    assert send_message(db_session, rows[FIRST].id, WORKER).outcome is SendOutcome.CANCELLED


def test_a_reply_cancels_the_sequence(db_session: Session) -> None:
    """A person who replied is no longer emailed (D-082)."""
    _, rows = _scheduled(db_session)
    _person(db_session, rows[FIRST]).replied_at = clock.now()
    db_session.flush()

    assert send_message(db_session, rows[FIRST].id, WORKER).outcome is SendOutcome.CANCELLED
    assert {row.status for row in rows.values()} == {Status.CANCELLED}


def test_an_address_marked_invalid_cancels_the_sequence(db_session: Session) -> None:
    """A bounce marked the exact address invalid (D-096): the message is cancelled."""
    _, rows = _scheduled(db_session)
    db_session.get(PersonEmail, rows[FIRST].person_email_id).is_invalid = True
    db_session.flush()

    assert send_message(db_session, rows[FIRST].id, WORKER).outcome is SendOutcome.CANCELLED


def test_cooling_off_blocks_a_new_campaign_first_email(db_session: Session) -> None:
    """Step 1 to a person contacted 10 days ago is cancelled: cooling-off is 90 days (D-073)."""
    _, rows = _scheduled(db_session)
    _person(db_session, rows[FIRST]).last_contacted_at = clock.now() - timedelta(days=10)
    db_session.flush()

    assert send_message(db_session, rows[FIRST].id, WORKER).outcome is SendOutcome.CANCELLED


def test_a_follow_up_is_not_blocked_by_cooling_off_and_stays_in_the_thread(
    db_session: Session,
) -> None:
    """After step 1 the person counts as recently contacted, yet step 2 still goes (D-082)."""
    campaign, rows = _scheduled(db_session)
    send_message(db_session, rows[FIRST].id, WORKER)
    freeze_clock_at(MONDAY_10)
    scheduler_tick(db_session)
    assert rows[SECOND].status is Status.SCHEDULED

    run = send_message(db_session, rows[SECOND].id, WORKER)

    assert run.outcome is SendOutcome.SENT
    copy = db_session.scalars(
        select(OutboxMessage).where(OutboxMessage.outreach_message_id == rows[SECOND].id)
    ).one()
    assert copy.headers["In-Reply-To"]
    assert rows[SECOND].thread_id == rows[FIRST].thread_id
    assert campaign.status is CampaignStatus.RUNNING  # step 3 is still waiting


def test_the_row_does_not_count_against_its_own_daily_cap(db_session: Session) -> None:
    """Caps of 1 a day and 1 an hour: the scheduled row must not make its own recheck defer."""
    freeze_clock_at(WEDNESDAY_10)
    _set_caps_to_one(db_session)
    _, rows = _scheduled(db_session)
    assert rows[FIRST].status is Status.SCHEDULED  # it counts as 1 of 1 now, but not against itself

    assert send_message(db_session, rows[FIRST].id, WORKER).outcome is SendOutcome.SENT


def test_a_cap_reached_since_scheduling_defers_the_row_with_its_reason(
    db_session: Session,
) -> None:
    """Another message used the day's only slot after the tick: this one is deferred, not sent."""
    freeze_clock_at(WEDNESDAY_10)
    _set_caps_to_one(db_session)
    _, rows = _scheduled(db_session)
    make_counted_message(
        db_session,
        mailbox=db_session.get(Mailbox, rows[FIRST].mailbox_id),
        when=clock.now() - timedelta(minutes=5),
    )

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.DEFERRED
    assert rows[FIRST].status is Status.DEFERRED
    assert rows[FIRST].defer_reason == "daily_cap"
    assert rows[FIRST].next_retry_at > clock.now()
    assert (rows[FIRST].claimed_by, _copies(db_session)) == (None, 0)


def _fail_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the sender fail the way a mail server would; the text must never be stored."""

    def boom(db: Session, message: OutreachMessage) -> None:
        raise RuntimeError("550 mailbox unavailable for jane@acme.example")

    monkeypatch.setattr(sending, "deliver_message", boom)


def test_a_failed_send_is_retried_after_30_minutes_4_hours_and_20_hours_then_fails(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-097: four attempts; retry slots at +30 min, +4 h, +20 h; then failed, rep alerted."""
    campaign, rows = _scheduled(db_session)
    first = rows[FIRST]
    _fail_delivery(monkeypatch)

    for attempt, delay in enumerate(RETRY_DELAYS, start=1):
        moment = clock.now()
        run = send_message(db_session, first.id, WORKER)
        assert run.outcome is SendOutcome.RETRY_SCHEDULED
        assert (first.status, first.attempts) == (Status.SCHEDULED, attempt)
        assert abs((first.scheduled_for - (moment + delay)).total_seconds()) < 5
        assert first.next_retry_at == first.scheduled_for
        # Not due yet: a call now claims nothing.
        assert send_message(db_session, first.id, WORKER).claimed is False
        freeze_clock_at(first.scheduled_for + timedelta(seconds=1))

    run = send_message(db_session, first.id, WORKER)

    assert run.outcome is SendOutcome.FAILED
    assert (first.status, first.attempts) == (Status.FAILED, 4)
    assert _copies(db_session) == 0
    attempts = db_session.scalars(
        select(SendAttempt)
        .where(SendAttempt.message_id == first.id)
        .order_by(SendAttempt.attempt_number)
    ).all()
    assert [a.error_class for a in attempts] == ["RuntimeError"] * 4  # class only, no text
    assert {rows[SECOND].status, rows[THIRD].status} == {Status.CANCELLED}
    alert = db_session.scalars(
        select(Notification).where(Notification.outreach_message_id == first.id)
    ).one()
    assert (alert.type, alert.user_id) == (NotificationType.FAILED_SEND, campaign.owner_id)
    assert "jane" not in alert.title
    assert campaign.status is CampaignStatus.COMPLETED


def test_an_email_that_cannot_be_built_fails_at_once_without_retries(db_session: Session) -> None:
    """M5-A7 6b: a draft with no text fails immediately, attempt counted, rep alerted."""
    _, rows = _scheduled(db_session)
    db_session.get(EmailDraft, rows[FIRST].draft_id).body = ""
    db_session.flush()

    run = send_message(db_session, rows[FIRST].id, WORKER)

    assert run.outcome is SendOutcome.FAILED
    assert (rows[FIRST].status, rows[FIRST].attempts) == (Status.FAILED, 1)
    attempt = db_session.scalars(select(SendAttempt)).one()
    assert attempt.error_class == EMAIL_NOT_READY
    assert db_session.scalar(select(func.count()).select_from(Notification)) == 1


def test_a_failed_send_leaves_no_half_written_copy(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivery that fails: no Outbox copy, no touch, last_contacted_at unchanged."""
    _, rows = _scheduled(db_session)
    _fail_delivery(monkeypatch)

    send_message(db_session, rows[FIRST].id, WORKER)

    assert _copies(db_session) == 0
    assert db_session.scalar(select(func.count()).select_from(Touch)) == 0
    assert _person(db_session, rows[FIRST]).last_contacted_at is None
