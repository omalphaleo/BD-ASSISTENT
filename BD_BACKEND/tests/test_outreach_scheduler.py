"""Tests of the scheduler tick on a real PostgreSQL (M5-A5).

Needed because the tick decides what may go out and why the rest waits (D-082, D-083): it only
looks at running campaigns, schedules due first emails, makes a follow-up wait for the step before
it and recomputes its due time from step 1's real send, puts follow-ups before first emails, writes
a defer reason and a wake-up time instead of dropping a message, and changes nothing when run
twice. Data is synthetic; the clock is set with `freeze_clock_at`, so no test depends on the time
it runs.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from factories.compliance import make_opt_out
from factories.core import make_user
from factories.outreach import freeze_clock_at, make_startable_campaign, start_campaign_at
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignStatus, EmailDraft
from app.content.models import EmailStructureStep
from app.core import clock
from app.core.clock_service import advance
from app.core.models import Setting, User, UserRole
from app.leads.models import PersonEmail
from app.outreach import campaign_control as control
from app.outreach import scheduler
from app.outreach.calendar import follow_up_due
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.scheduler import scheduler_tick

IST = ZoneInfo("Asia/Kolkata")
# Wednesday 9 December 2026, 10:00 in Kolkata (UTC+5:30): inside the sending window.
WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)
FIRST, SECOND, THIRD = (
    EmailStructureStep.FIRST_EMAIL,
    EmailStructureStep.FOLLOW_UP_1,
    EmailStructureStep.FOLLOW_UP_2,
)
SCHEDULED = OutreachMessageStatus.SCHEDULED
PLANNED = OutreachMessageStatus.PLANNED
DEFERRED = OutreachMessageStatus.DEFERRED


@pytest.fixture(autouse=True)
def _real_clock() -> Iterator[None]:
    """Give every test the real clock back afterwards (freeze_clock_at shifts it)."""
    yield
    clock.reset_offset()


def _running(db: Session, *, leads: int = 1) -> Campaign:
    """A started campaign (rows planned) at WEDNESDAY_10."""
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db, leads=leads)
    start_campaign_at(db, campaign, WEDNESDAY_10)  # first email is planned 25-30 s after Start
    return campaign


def _rows(
    db: Session, campaign: Campaign
) -> dict[tuple[object, EmailStructureStep], OutreachMessage]:
    """The campaign's queue rows keyed by (person id, step)."""
    out = {}
    for message in db.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    ):
        out[(message.person_id, db.get(EmailDraft, message.draft_id).step)] = message
    return out


def _by_step(db: Session, campaign: Campaign) -> dict[EmailStructureStep, OutreachMessage]:
    """The rows of a one-lead campaign by step."""
    return {step: message for (_, step), message in _rows(db, campaign).items()}


def _set_setting(db: Session, key: str, value: object) -> None:
    """Save one sending setting row."""
    db.add(Setting(key=key, value=value))
    db.flush()


def _mark_sent(message: OutreachMessage, when: datetime) -> None:
    """Turn a row into a sent one (what A7 will do after a real send)."""
    message.status = OutreachMessageStatus.SENT
    message.scheduled_for = when
    message.sent_at = when


def _snapshot(db: Session) -> list[tuple]:
    """Every queue row's state, for comparing before and after a second tick."""
    db.expire_all()
    rows = db.scalars(select(OutreachMessage).order_by(OutreachMessage.id))
    return [
        (m.id, m.status, m.planned_for, m.scheduled_for, m.defer_reason, m.next_retry_at)
        for m in rows
    ]


# --- first emails ---


def test_tick_schedules_a_due_first_email(db_session: Session) -> None:
    """A running campaign's first email inside the window becomes scheduled for now."""
    campaign = _running(db_session)
    result = scheduler_tick(db_session)
    rows = _by_step(db_session, campaign)
    assert (result.ran, result.considered, result.scheduled) == (True, 1, 1)
    assert rows[FIRST].status is SCHEDULED
    assert abs(rows[FIRST].scheduled_for - clock.now()) < timedelta(minutes=1)
    assert rows[FIRST].defer_reason is None


def test_follow_ups_wait_for_step_one_to_be_sent(db_session: Session) -> None:
    """Steps 2 and 3 stay planned and untouched while step 1 has not been sent."""
    campaign = _running(db_session)
    scheduler_tick(db_session)
    rows = _by_step(db_session, campaign)
    assert (rows[SECOND].status, rows[THIRD].status) == (PLANNED, PLANNED)


def test_tick_ignores_paused_and_unstarted_campaigns(db_session: Session) -> None:
    """Held rows of a paused campaign, and rows of a campaign that is not running, are skipped."""
    paused = _running(db_session)
    control.pause_campaign(
        db_session, db_session.get(User, paused.owner_id), paused.id, pause_reason="Test pause"
    )
    other = _running(db_session)
    db_session.get(Campaign, other.id).status = CampaignStatus.PAUSED  # planned rows, not running
    db_session.flush()
    result = scheduler_tick(db_session)
    assert result.considered == 0
    assert {m.status for m in _by_step(db_session, paused).values()} == {OutreachMessageStatus.HELD}
    assert {m.status for m in _by_step(db_session, other).values()} == {PLANNED}


def test_resume_makes_held_messages_schedulable_again(db_session: Session) -> None:
    """After an explicit resume the first email waits out the 25-30 s warm-up, then a tick
    picks it up (D-015)."""
    campaign = _running(db_session)
    owner = db_session.get(User, campaign.owner_id)
    control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    assert scheduler_tick(db_session).considered == 0
    freeze_clock_at(WEDNESDAY_10 + timedelta(minutes=14, seconds=50))  # 10 s before a slot
    control.resume_campaign(db_session, owner, campaign.id)
    # Right after Resume nothing is due yet: the warm-up gives a safety window to pause again.
    assert scheduler_tick(db_session).scheduled == 0
    freeze_clock_at(clock.now() + timedelta(seconds=31))
    assert scheduler_tick(db_session).scheduled == 1


def test_second_tick_changes_nothing(db_session: Session) -> None:
    """Running the tick again with nothing new leaves every row exactly as it was."""
    _running(db_session, leads=3)
    scheduler_tick(db_session)
    before = _snapshot(db_session)
    again = scheduler_tick(db_session)
    assert (again.considered, again.scheduled, again.corrected_follow_ups) == (0, 0, 0)
    assert _snapshot(db_session) == before


# --- follow-ups ---


def _send_step_one(
    db: Session, campaign: Campaign, when: datetime
) -> dict[EmailStructureStep, OutreachMessage]:
    """Mark step 1 sent at `when` and return the rows."""
    rows = _by_step(db, campaign)
    _mark_sent(rows[FIRST], when)
    db.flush()
    return rows


def test_tick_recomputes_follow_up_due_times_from_the_real_send(db_session: Session) -> None:
    """Step 2 is due 3 days after step 1's send; step 3 is due 7 days after step 2's send, and
    is only corrected once step 2 was sent (relative gaps "0,3,7", T-358)."""
    campaign = _running(db_session)
    sent_at = WEDNESDAY_10 - timedelta(days=1)
    rows = _send_step_one(db_session, campaign, sent_at)
    result = scheduler_tick(db_session)
    window_start = time(9, 0)
    assert result.corrected_follow_ups == 1  # step 3 waits for step 2's real send
    assert rows[SECOND].planned_for == follow_up_due(sent_at, 3, IST, window_start)
    second_sent_at = sent_at + timedelta(days=3, hours=1)
    _mark_sent(rows[SECOND], second_sent_at)
    db_session.flush()
    assert scheduler_tick(db_session).corrected_follow_ups == 1
    assert rows[THIRD].planned_for == follow_up_due(second_sent_at, 7, IST, window_start)


def test_follow_up_is_scheduled_when_due_and_step_three_waits_for_step_two(
    db_session: Session,
) -> None:
    """Fri step 1 -> Mon step 2 (weekend rollover); step 3 waits for step 2 (decision 2b)."""
    campaign = _running(db_session)
    rows = _send_step_one(db_session, campaign, WEDNESDAY_10 - timedelta(days=5))  # Friday Dec 4
    # +3 calendar days from Friday Dec 4 is Mon Dec 7 09:00 IST (1 biz day; default min_gap=1).
    freeze_clock_at(datetime(2026, 12, 7, 3, 30, tzinfo=UTC))  # Monday Dec 7 09:00 IST
    result = scheduler_tick(db_session)
    assert rows[SECOND].status is SCHEDULED
    assert rows[THIRD].status is PLANNED  # its own date has not come, and step 2 is not sent
    assert result.scheduled == 1


def test_step_three_stays_planned_even_when_due_until_step_two_is_sent(db_session: Session) -> None:
    """With step 1 sent long ago, step 3 still waits for step 2 to be sent, then goes."""
    campaign = _running(db_session)
    rows = _send_step_one(db_session, campaign, WEDNESDAY_10 - timedelta(days=30))
    scheduler_tick(db_session)
    assert (rows[SECOND].status, rows[THIRD].status) == (SCHEDULED, PLANNED)
    _mark_sent(rows[SECOND], WEDNESDAY_10)
    db_session.flush()
    # Step 3 is due 7 days after step 2's real send ("0,3,7", T-358), so one hour is too early.
    freeze_clock_at(WEDNESDAY_10 + timedelta(hours=1))
    scheduler_tick(db_session)
    assert rows[THIRD].status is PLANNED
    freeze_clock_at(WEDNESDAY_10 + timedelta(days=7, hours=1))
    scheduler_tick(db_session)
    assert rows[THIRD].status is SCHEDULED


def test_follow_ups_go_before_first_emails_when_capacity_is_short(db_session: Session) -> None:
    """With room for one email, a due follow-up takes it ahead of an older first email (D-082)."""
    first_only = _running(db_session)
    follow_up = _running(db_session)
    # Each campaign has its own rep and mailbox; move every row to one mailbox so they compete.
    shared = db_session.scalar(select(Mailbox).where(Mailbox.owner_id == first_only.owner_id))
    for message in db_session.scalars(select(OutreachMessage)):
        message.mailbox_id = shared.id
    rows = _send_step_one(db_session, follow_up, WEDNESDAY_10 - timedelta(days=5))
    for key in ("sending.mailbox_daily_cap", "sending.mailbox_hourly_cap"):
        _set_setting(db_session, key, 1)
    # The first email was planned earlier than anything else, yet the follow-up wins the slot.
    first = _by_step(db_session, first_only)[FIRST]
    first.planned_for = WEDNESDAY_10 - timedelta(hours=1)
    scheduler_tick(db_session)
    assert rows[SECOND].status is SCHEDULED
    assert (first.status, first.defer_reason) == (DEFERRED, "daily_cap")


# --- deferring ---


def test_outside_the_window_the_message_is_deferred_with_a_wake_up_time(
    db_session: Session,
) -> None:
    """A first email planned for 20:00 local (never inside the window) is deferred
    outside_window until 09:00 next day; one that missed its window pauses instead."""
    campaign = _running(db_session)
    _by_step(db_session, campaign)[FIRST].planned_for = WEDNESDAY_10 + timedelta(hours=10)
    freeze_clock_at(WEDNESDAY_10 + timedelta(hours=10))
    scheduler_tick(db_session)
    message = _by_step(db_session, campaign)[FIRST]
    assert (message.status, message.defer_reason) == (DEFERRED, "outside_window")
    assert message.next_retry_at == datetime(2026, 12, 10, 3, 30, tzinfo=UTC)


def test_a_deferred_message_is_left_alone_until_its_wake_up_time(db_session: Session) -> None:
    """A deferred row is skipped before next_retry_at and scheduled once the window opens."""
    campaign = _running(db_session)
    _by_step(db_session, campaign)[FIRST].planned_for = WEDNESDAY_10 + timedelta(hours=10)
    freeze_clock_at(WEDNESDAY_10 + timedelta(hours=10))
    scheduler_tick(db_session)
    freeze_clock_at(WEDNESDAY_10 + timedelta(hours=12))
    assert scheduler_tick(db_session).considered == 0  # still 22:00 local, before the wake-up
    freeze_clock_at(datetime(2026, 12, 10, 4, 30, tzinfo=UTC))  # Thursday 10:00 local
    result = scheduler_tick(db_session)
    message = _by_step(db_session, campaign)[FIRST]
    assert (result.scheduled, message.status, message.defer_reason) == (1, SCHEDULED, None)
    assert message.next_retry_at is None


def test_daily_cap_defers_the_rest_and_counts_this_ticks_own_decisions(db_session: Session) -> None:
    """With a daily cap of 1 and three leads, one is scheduled and two are deferred daily_cap."""
    _running(db_session, leads=3)
    # The hourly cap must not exceed the daily cap or both fall back to the defaults.
    for key in ("sending.mailbox_daily_cap", "sending.mailbox_hourly_cap"):
        _set_setting(db_session, key, 1)
    result = scheduler_tick(db_session)
    assert (result.scheduled, result.deferred) == (1, {"daily_cap": 2})


def test_a_changed_setting_applies_on_the_next_tick(db_session: Session) -> None:
    """Raising the cap lets a deferred message through once its wake-up time has passed."""
    campaign = _running(db_session, leads=2)
    for key in ("sending.mailbox_daily_cap", "sending.mailbox_hourly_cap"):
        _set_setting(db_session, key, 1)
    scheduler_tick(db_session)
    deferred = [m for m in _rows(db_session, campaign).values() if m.status is DEFERRED]
    assert len(deferred) == 1
    for row in db_session.scalars(select(Setting).where(Setting.key.like("sending.mailbox_%"))):
        row.value = 30 if row.key.endswith("daily_cap") else 8
    db_session.flush()
    freeze_clock_at(datetime(2026, 12, 10, 4, 30, tzinfo=UTC))
    assert scheduler_tick(db_session).scheduled == 1


def test_an_opted_out_lead_is_still_scheduled_here(db_session: Session) -> None:
    """The scheduler leaves opt-outs to the send-time recheck (A7), which cancels before sending."""
    campaign = _running(db_session)
    person_id = _by_step(db_session, campaign)[FIRST].person_id
    address = db_session.scalar(select(PersonEmail).where(PersonEmail.person_id == person_id))
    make_opt_out(db_session, email_normalized=address.normalized_address)
    assert scheduler_tick(db_session).scheduled == 1


# --- the batch limit, the lock and the clock ---


def test_a_tick_judges_at_most_the_batch_limit(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a batch of 2 and three due leads, one waits for the next tick."""
    _running(db_session, leads=3)
    monkeypatch.setattr(scheduler, "MAX_MESSAGES_PER_TICK", 2)
    assert scheduler_tick(db_session).considered == 2
    assert scheduler_tick(db_session).considered == 1


def test_the_tick_loads_the_saved_test_clock_first(db_session: Session) -> None:
    """A worker process starts with offset 0; the tick copies the persisted admin offset."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    advance(db_session, admin, days=3)
    persisted = clock.get_admin_offset()
    assert persisted == timedelta(days=3)
    clock.set_admin_offset(timedelta(0))  # a fresh process that has not read the row yet
    scheduler_tick(db_session)
    assert clock.get_admin_offset() == persisted
