"""Tests of the 15-minute start slots, their server-side check and their use by Start and Resume.

Needed because a rep may now begin a campaign at a chosen slot: the list must follow the live
sending settings (no built-in 09:00 or 17:00), keep a one-hour buffer before the window end,
hide past and infeasible slots, and the start and resume services plus the scheduler must honour
the chosen time. Real PostgreSQL; users and data are synthetic; time is shifted with
freeze_clock_at, which stands in for core.clock.now().
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.outreach import (
    freeze_clock_at,
    make_counted_message,
    make_mailbox,
    make_startable_campaign,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignStatus, EmailDraft
from app.config import get_settings
from app.content.models import EmailStructureStep
from app.core import services
from app.core.clock import reset_offset
from app.core.models import Setting, User
from app.db import get_session
from app.main import app as real_app
from app.outreach import campaign_control, start_slots
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.scheduler import scheduler_tick
from app.outreach.start_slots import InvalidStartSlotError, validate_start_slot
from app.outreach.throttle import GRAPH_SEND_OVERHEAD, SEND_INTERVAL

INDIA = ZoneInfo("Asia/Kolkata")
MONDAY = date(2026, 12, 14)
SATURDAY = date(2026, 12, 19)


def _at(hour: int, minute: int = 0, second: int = 0, day: date = MONDAY) -> datetime:
    """A local (India) wall-clock instant on `day`."""
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=INDIA)


@pytest.fixture(autouse=True)
def _clock_before_the_window() -> Iterator[None]:
    """Monday 06:00 India time (before any window), undone after each test."""
    freeze_clock_at(_at(6))
    yield
    reset_offset()


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _set(db: Session, key: str, value: object) -> None:
    """Save one setting row (the settings store the slots read their window and caps from)."""
    db.add(Setting(key=key, value=value))
    db.flush()


def _window(db: Session, start: str, end: str) -> None:
    """Configure the sending window (admin setting), the thing the slots must follow."""
    _set(db, "sending.window_start", start)
    _set(db, "sending.window_end", end)


def _slots(db: Session, mailbox: Mailbox, leads: int, day: date = MONDAY):
    """The available-slots answer for the mailbox, in the India zone."""
    return start_slots.get_available_start_slots(
        db, mailbox_id=mailbox.id, eligible_lead_count=leads, target_date=day, zone=INDIA
    )


def _labels(answer) -> list[str]:
    """The HH:MM labels of the offered slots."""
    return [slot.start_local for slot in answer.slots]


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _owner_mailbox(db: Session, campaign: Campaign) -> Mailbox:
    """The campaign owner's mailbox."""
    return db.scalars(select(Mailbox).where(Mailbox.owner_id == campaign.owner_id)).one()


def _first_emails(db: Session, campaign: Campaign) -> list[OutreachMessage]:
    """The campaign's first-email rows ordered by planned time."""
    return list(
        db.scalars(
            select(OutreachMessage)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                OutreachMessage.campaign_id == campaign.id,
                EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
            )
            .order_by(OutreachMessage.planned_for, OutreachMessage.id)
        )
    )


# --- the slot list ---


def test_slots_follow_the_configured_window_not_a_built_in_one(db_session: Session) -> None:
    """With a 10:00-18:00 window the slots run from 10:00 and never use 09:xx or 17:xx rules."""
    _window(db_session, "10:00", "18:00")
    answer = _slots(db_session, make_mailbox(db_session), leads=1)
    labels = _labels(answer)
    assert (answer.window_start_local, answer.window_end_local) == ("10:00", "18:00")
    assert labels[0] == "10:00" and labels[1] == "10:15"
    assert all(label >= "10:00" for label in labels)  # nothing from the old 09:00 start
    # One email needs 40 s + the 60 min buffer, so 16:45 is the last slot that fits before 18:00
    # (17:00 would end at 18:00:40); a 17:00 slot proves the window end is not hard-wired.
    assert labels[-1] == "16:45"
    assert answer.buffer_minutes == 60
    assert answer.unavailable_reason is None


def test_one_hour_buffer_hides_slots_that_cannot_finish(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """180 min of sending + 60 min buffer in a 10:00-18:00 window: 14:00 is the last slot."""
    _window(db_session, "10:00", "18:00")
    _set(db_session, "sending.mailbox_daily_cap", 500)
    _set(db_session, "sending.mailbox_hourly_cap", 200)
    # 200 emails x (30 s gap + 24 s overhead) = 180 minutes exactly.
    monkeypatch.setattr(start_slots, "GRAPH_SEND_OVERHEAD", timedelta(seconds=24))
    answer = _slots(db_session, make_mailbox(db_session), leads=200)
    assert (answer.estimated_send_minutes, answer.total_required_minutes) == (180, 240)
    labels = _labels(answer)
    assert labels[0] == "10:00" and labels[-1] == "14:00"  # 14:00 + 240 min = 18:00 exactly
    assert "14:15" not in labels


def test_a_batch_longer_than_the_window_returns_no_slots_and_a_reason(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch needing more than 480 min (with the buffer) gives [] and explains the numbers."""
    _window(db_session, "10:00", "18:00")
    _set(db_session, "sending.mailbox_daily_cap", 500)
    _set(db_session, "sending.mailbox_hourly_cap", 200)
    monkeypatch.setattr(start_slots, "GRAPH_SEND_OVERHEAD", timedelta(seconds=120))  # 150 s each
    answer = _slots(db_session, make_mailbox(db_session), leads=200)  # 500 min to send
    assert answer.slots == []
    assert answer.total_required_minutes == 560 > 480
    assert "560 min" in answer.unavailable_reason
    assert "60 min safety buffer" in answer.unavailable_reason
    assert answer.next_available_date == date(2026, 12, 15)


def test_past_slots_of_today_are_hidden(db_session: Session) -> None:
    """At 12:07 the first offered slot is 12:15; nothing earlier today is listed."""
    freeze_clock_at(_at(12, 7))
    answer = _slots(db_session, make_mailbox(db_session), leads=1)
    assert _labels(answer)[0] == "12:15"


def test_a_weekend_has_no_slots(db_session: Session) -> None:
    """Saturday is not a sending day: no slots, a reason and Monday as the next day."""
    answer = _slots(db_session, make_mailbox(db_session), leads=1, day=SATURDAY)
    assert answer.slots == []
    assert "not a sending day" in answer.unavailable_reason
    assert answer.next_available_date == date(2026, 12, 21)


def test_a_batch_over_the_daily_cap_has_no_slots(db_session: Session) -> None:
    """31 emails against the default daily cap of 30 leave no slot and name the cap."""
    answer = _slots(db_session, make_mailbox(db_session), leads=31)
    assert answer.slots == []
    assert "daily cap (30)" in answer.unavailable_reason


def test_the_hourly_cap_stretches_the_send_time(db_session: Session) -> None:
    """Over the hourly cap (8) the mailbox waits for the next hour, which counts as send time."""
    answer = _slots(db_session, make_mailbox(db_session), leads=17)  # 3 hours of cap waits
    assert answer.estimated_send_minutes >= 2 * 60


def test_start_now_is_offered_only_inside_the_window_with_room_for_the_buffer(
    db_session: Session,
) -> None:
    """Start-now needs an open window and room for batch plus buffer, and has a finish time."""
    mailbox = make_mailbox(db_session)
    before_window = _slots(db_session, mailbox, leads=1)  # 06:00, window opens at 09:00
    assert (before_window.start_now_available, before_window.start_now_finish_at) == (False, None)

    freeze_clock_at(_at(10, 0))
    inside = _slots(db_session, mailbox, leads=1)
    assert inside.start_now_available
    assert inside.start_now_finish_at is not None
    assert timedelta(seconds=30) < inside.start_now_finish_at - _at(10, 0) < timedelta(seconds=60)

    freeze_clock_at(_at(16, 30))  # 30 min left, the buffer alone needs 60
    assert not _slots(db_session, mailbox, leads=1).start_now_available


def test_next_available_date_is_always_the_next_sending_day(db_session: Session) -> None:
    """Even when slots exist the answer names the next business day (Friday -> Monday)."""
    mailbox = make_mailbox(db_session)
    assert _slots(db_session, mailbox, leads=1).next_available_date == date(2026, 12, 15)
    friday = _slots(db_session, mailbox, leads=1, day=date(2026, 12, 18))
    assert friday.next_available_date == date(2026, 12, 21)


# --- time-aware overlap with emails already queued on the mailbox ---


def test_a_morning_follow_up_does_not_shrink_the_afternoon_slots(db_session: Session) -> None:
    """A follow-up queued at 09:00 leaves 15:45 offered for a 2-lead campaign (not 13:45)."""
    mailbox = make_mailbox(db_session)
    make_counted_message(
        db_session, mailbox=mailbox, when=_at(9).astimezone(UTC),
        status=OutreachMessageStatus.SCHEDULED,
    )  # fmt: skip
    answer = _slots(db_session, mailbox, leads=2)
    labels = _labels(answer)
    assert "15:45" in labels  # 15:45 + ~80 s + 60 min buffer still ends before 17:00
    assert labels[-1] == "15:45"
    assert answer.unavailable_reason is None


def test_a_slot_overlapping_a_queued_email_is_excluded(db_session: Session) -> None:
    """An email planned 11:30:20 blocks the 11:30 slot (its span overlaps); 11:15 and 11:45 stay."""
    mailbox = make_mailbox(db_session)
    make_counted_message(
        db_session, mailbox=mailbox, when=_at(11, 30, 20).astimezone(UTC),
        status=OutreachMessageStatus.PLANNED,
    )  # fmt: skip
    labels = _labels(_slots(db_session, mailbox, leads=2))  # 2 emails span 11:30:00-11:31:20
    assert "11:30" not in labels
    assert "11:15" in labels and "11:45" in labels


def test_a_slot_right_before_a_queued_email_must_leave_the_pacing_gap(
    db_session: Session,
) -> None:
    """A queued email at 11:45:00 blocks 11:30 only if the 2-lead span reaches it (it does not)."""
    mailbox = make_mailbox(db_session)
    make_counted_message(
        db_session, mailbox=mailbox, when=_at(11, 45).astimezone(UTC),
        status=OutreachMessageStatus.SCHEDULED,
    )  # fmt: skip
    labels = _labels(_slots(db_session, mailbox, leads=2))
    assert "11:30" in labels and "11:45" not in labels


def test_all_slots_blocked_by_the_queue_explain_why(db_session: Session) -> None:
    """When queued emails block every remaining slot the reason names the mailbox queue."""
    _window(db_session, "10:00", "12:00")  # with the buffer, only 10:00-10:45 can start
    mailbox = make_mailbox(db_session)
    for minute in (0, 15, 30, 45):
        make_counted_message(
            db_session,
            mailbox=mailbox,
            when=_at(10, minute, 10).astimezone(UTC),
            status=OutreachMessageStatus.SCHEDULED,
        )
    answer = _slots(db_session, mailbox, leads=1)
    assert answer.slots == []
    assert "already queued" in answer.unavailable_reason


def _queue_batch(db: Session, mailbox: Mailbox, first: datetime, count: int) -> None:
    """Queue `count` waiting emails on the mailbox one email-slot (40 s) apart from `first`.

    Stands in for a follow-up batch of another campaign already planned on the mailbox.
    """
    for index in range(count):
        make_counted_message(
            db,
            mailbox=mailbox,
            when=(first + index * (SEND_INTERVAL + GRAPH_SEND_OVERHEAD)).astimezone(UTC),
            status=OutreachMessageStatus.SCHEDULED,
        )


def test_a_follow_up_batch_blocks_every_slot_inside_its_busy_block(db_session: Session) -> None:
    """60 follow-ups at 09:00-09:40 hide 09:00/09:15/09:30; 09:45 is first, 15:45 stays open."""
    _set(db_session, "sending.mailbox_daily_cap", 500)
    _set(db_session, "sending.mailbox_hourly_cap", 500)
    mailbox = make_mailbox(db_session)
    _queue_batch(db_session, mailbox, _at(9), 60)  # one block [09:00:00, 09:40:00)
    labels = _labels(_slots(db_session, mailbox, leads=2))
    assert not {"09:00", "09:15", "09:30"} & set(labels)
    assert labels[0] == "09:45"  # the first grid mark at or after the block end
    assert labels[-1] == "15:45"  # the afternoon is untouched by the morning batch


def test_a_slot_whose_span_reaches_a_queued_follow_up_is_blocked(db_session: Session) -> None:
    """A 2-lead campaign at 15:45 (80 s) collides with a follow-up queued at 15:46 and is hidden."""
    mailbox = make_mailbox(db_session)
    make_counted_message(
        db_session,
        mailbox=mailbox,
        when=_at(15, 46).astimezone(UTC),
        status=OutreachMessageStatus.SCHEDULED,
    )
    labels = _labels(_slots(db_session, mailbox, leads=2))
    assert "15:45" not in labels
    assert "15:30" in labels  # 15:30 ends at 15:31:20, well before the follow-up


def test_a_busy_block_from_a_start_now_clock_blocks_start_now(db_session: Session) -> None:
    """With the mailbox sending 10:00-10:05, "Start now" at 10:01 is refused, 10:10 is allowed."""
    mailbox = make_mailbox(db_session)
    _queue_batch(db_session, mailbox, _at(10), 7)  # block [10:00:00, 10:04:40)
    freeze_clock_at(_at(10, 1))
    assert not _slots(db_session, mailbox, leads=1).start_now_available
    freeze_clock_at(_at(10, 10))
    assert _slots(db_session, mailbox, leads=1).start_now_available


# --- the server-side check ---


def test_validate_accepts_an_offered_slot_and_refuses_others(db_session: Session) -> None:
    """An offered slot passes; an off-grid minute, a past time and a naive time are refused."""
    mailbox = make_mailbox(db_session)
    offered = _slots(db_session, mailbox, leads=1).slots[2].start_at  # 09:30 default window
    validate_start_slot(
        db_session, mailbox_id=mailbox.id, eligible_lead_count=1, scheduled_start_at=offered
    )
    for bad in (_at(10, 7), _at(5, 0), _at(17, 0), datetime(2026, 12, 14, 10, 0)):
        with pytest.raises(InvalidStartSlotError):
            validate_start_slot(
                db_session, mailbox_id=mailbox.id, eligible_lead_count=1, scheduled_start_at=bad
            )


# --- Start and Resume with a slot, and the scheduler ---


def test_start_with_a_slot_queues_the_first_email_at_the_slot_staggered(
    db_session: Session,
) -> None:
    """Start at 11:30: three first emails are planned 11:30:00, 11:30:30, 11:31:00."""
    campaign = make_startable_campaign(db_session, leads=3)
    owner = db_session.get(User, campaign.owner_id)
    slot = _at(11, 30).astimezone(UTC)
    campaign_control.start_campaign(db_session, owner, campaign.id, scheduled_start_at=slot)
    planned = [message.planned_for for message in _first_emails(db_session, campaign)]
    assert planned == [slot, slot + timedelta(seconds=30), slot + timedelta(seconds=60)]
    assert db_session.get(Campaign, campaign.id).scheduled_start_at == slot


def test_start_refuses_an_unavailable_slot_over_http(db_session: Session, app: FastAPI) -> None:
    """A past or off-grid slot is a 422 invalid_start_slot and the campaign stays approved."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, db_session.get(User, campaign.owner_id))
    for bad in (_at(5).isoformat(), _at(11, 7).isoformat()):
        response = client.post(f"/campaigns/{campaign.id}/start", json={"scheduled_start_at": bad})
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_start_slot"
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.APPROVED
    assert campaign.scheduled_start_at is None


def test_available_slots_route_is_owner_scoped(db_session: Session, app: FastAPI) -> None:
    """The route lists slots for the rep's own mailbox and answers 404 for another rep's."""
    campaign = make_startable_campaign(db_session)
    client = _client(db_session, app, db_session.get(User, campaign.owner_id))
    query = {"eligible_count": 3, "date": MONDAY.isoformat(), "tz": "Asia/Kolkata"}
    own = client.get(
        "/campaigns/available-slots",
        params={**query, "mailbox_id": _owner_mailbox(db_session, campaign).id},
    )
    assert own.status_code == 200, own.text
    assert own.json()["slots"][0]["start_local"] == "09:00"
    other = make_mailbox(db_session, owner=make_user(db_session))
    assert (
        client.get(
            "/campaigns/available-slots", params={**query, "mailbox_id": other.id}
        ).status_code
        == 404
    )


def test_scheduler_holds_messages_until_the_slot_then_sends_in_order(
    db_session: Session,
) -> None:
    """Start at 11:30: nothing is scheduled at 10:00, then ticks schedule in staggered order."""
    campaign = make_startable_campaign(db_session, leads=3)
    owner = db_session.get(User, campaign.owner_id)
    freeze_clock_at(_at(10, 0))
    campaign_control.start_campaign(
        db_session, owner, campaign.id, scheduled_start_at=_at(11, 30).astimezone(UTC)
    )
    assert scheduler_tick(db_session).considered == 0  # 10:00: held until the slot

    freeze_clock_at(_at(11, 30, 5))  # first email (11:30:00) due, the other two are not
    assert scheduler_tick(db_session).scheduled == 1
    freeze_clock_at(_at(11, 31, 10))  # the remaining two are due now
    assert scheduler_tick(db_session).scheduled == 2

    emails = _first_emails(db_session, campaign)
    assert [message.status for message in emails] == [OutreachMessageStatus.SCHEDULED] * 3
    slots = [message.scheduled_for for message in emails]  # in planned (lead) order
    assert slots == sorted(slots) and len(set(slots)) == 3


def test_resume_with_a_slot_replans_held_emails_from_the_slot(db_session: Session) -> None:
    """Pause then Resume at 11:30: every held message is planned at or after 11:30."""
    campaign = make_startable_campaign(db_session, leads=2)
    owner = db_session.get(User, campaign.owner_id)
    freeze_clock_at(_at(10, 0))
    campaign_control.start_campaign(db_session, owner, campaign.id)
    campaign_control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    slot = _at(11, 30).astimezone(UTC)
    campaign_control.resume_campaign(db_session, owner, campaign.id, scheduled_start_at=slot)
    messages = db_session.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    ).all()
    assert all(message.planned_for >= slot for message in messages)
    assert min(message.planned_for for message in messages) == slot
