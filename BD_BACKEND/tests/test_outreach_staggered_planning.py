"""Tests of the staggered planned times of queued messages on a real PostgreSQL.

Needed because every lead of a batch used to get the same `planned_for`, although the sender
spaces real sends one gap apart; the preview now has to show distinct, realistic times in the
scheduler's order, roll past the sending window, and agree with what `scheduler_tick` does.
Data is synthetic; time is pinned by patching the `now` the planner and scheduler read.
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from factories.outreach import make_startable_campaign
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignLead, CampaignStatus, EmailDraft
from app.content.models import EmailStructureStep
from app.core.models import Setting, User
from app.outreach import planning, scheduler
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.planning import FIRST_EMAIL_DELAY, plan_messages, resolve_campaign_mailbox
from app.outreach.throttle import GRAPH_SEND_OVERHEAD, SEND_INTERVAL

INDIA = ZoneInfo("Asia/Kolkata")  # the default zone of a lead with no zone and no country
WINDOW = (time(9, 0), time(17, 0))  # the default sending window (D-083)
MONDAY = datetime(2026, 12, 14, tzinfo=INDIA)  # a business day


def _pin_planner_clock(monkeypatch: pytest.MonkeyPatch, first_slot: datetime) -> None:
    """Make the planner start so that the first email lands exactly on `first_slot`.

    Stands in for core.clock.now(): the real offset clock drifts by milliseconds, which would
    make exact-second assertions flaky.
    """
    start = first_slot - FIRST_EMAIL_DELAY
    monkeypatch.setattr(planning, "now", lambda: start)


def _planned_by_step(
    db: Session, campaign: Campaign
) -> dict[EmailStructureStep, list[OutreachMessage]]:
    """The campaign's queue rows per step, each list in lead order (created_at, id)."""
    leads = db.scalars(
        select(CampaignLead)
        .where(CampaignLead.campaign_id == campaign.id)
        .order_by(CampaignLead.created_at, CampaignLead.id)
    )
    order = {lead.person_id: index for index, lead in enumerate(leads)}
    by_step: dict[EmailStructureStep, list[OutreachMessage]] = {}
    rows = db.execute(
        select(OutreachMessage, EmailDraft.step)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .where(OutreachMessage.campaign_id == campaign.id)
    )
    for message, step in rows:
        by_step.setdefault(step, []).append(message)
    for messages in by_step.values():
        messages.sort(key=lambda message: order[message.person_id])
    return by_step


def _local(moment: datetime) -> str:
    """`YYYY-MM-DD HH:MM:SS` of an instant in the default (India) zone."""
    return moment.astimezone(INDIA).strftime("%Y-%m-%d %H:%M:%S")


def test_staggered_slot_follows_previous_by_one_interval_inside_the_window() -> None:
    """Inside the window the slot is exactly one send interval after the previous one."""
    first = MONDAY.replace(hour=9)
    assert planning.staggered_slot(first, None, INDIA, *WINDOW) == first
    assert planning.staggered_slot(first, first, INDIA, *WINDOW) == first + SEND_INTERVAL


def test_staggered_slot_rolls_past_the_window_to_the_next_business_day() -> None:
    """A slot at or after 17:00 moves to 09:00 of the next business day (Friday -> Monday)."""
    friday = datetime(2026, 12, 18, 16, 59, 50, tzinfo=INDIA)
    slot = planning.staggered_slot(friday, friday, INDIA, *WINDOW)  # 17:00:15 is outside
    assert _local(slot) == "2026-12-21 09:00:00"


def test_four_leads_are_staggered_for_every_step(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four leads from 09:00:00 are one send interval apart in step 1 and both follow-ups."""
    campaign = make_startable_campaign(db_session, leads=4)
    _pin_planner_clock(monkeypatch, MONDAY.replace(hour=9))
    plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    by_step = _planned_by_step(db_session, campaign)

    expected_offsets = [index * SEND_INTERVAL for index in range(4)]
    first_day = MONDAY.replace(hour=9)  # Monday 14 Dec
    follow_up_1_day = first_day + timedelta(days=3)  # Thursday 17 Dec
    follow_up_2_day = follow_up_1_day + timedelta(days=7)  # Thursday 24 Dec ("0,3,7": day 10)
    for step, day in (
        (EmailStructureStep.FIRST_EMAIL, first_day),
        (EmailStructureStep.FOLLOW_UP_1, follow_up_1_day),
        (EmailStructureStep.FOLLOW_UP_2, follow_up_2_day),
    ):
        planned = [message.planned_for for message in by_step[step]]
        assert planned == [day + offset for offset in expected_offsets]

    # The UI shows HH:MM, so 30 s steps group as 09:00, 09:00, 09:01, 09:01.
    first_emails = by_step[EmailStructureStep.FIRST_EMAIL]
    shown = [message.planned_for.astimezone(INDIA).strftime("%H:%M") for message in first_emails]
    assert shown == ["09:00", "09:00", "09:01", "09:01"]


def _plan_two_campaigns_on_one_mailbox(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> tuple[Campaign, Campaign]:
    """Plan campaign A (3 leads) then B (2 leads) on one shared mailbox, both starting Monday 09:00.

    B reuses A's owner and mailbox so the two follow-up batches (due Thursday) compete for it.
    """
    campaign_a = make_startable_campaign(db, leads=3)
    mailbox = resolve_campaign_mailbox(db, campaign_a)
    campaign_b = make_startable_campaign(
        db, owner=db.get(User, campaign_a.owner_id), leads=2, with_mailbox=False
    )
    _pin_planner_clock(monkeypatch, MONDAY.replace(hour=9))
    plan_messages(db, campaign_a, mailbox)
    plan_messages(db, campaign_b, mailbox)
    return campaign_a, campaign_b


def test_second_campaigns_follow_ups_queue_after_the_first_on_the_same_mailbox(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A's follow-ups run 09:00:00-09:01:00 on Thursday; B's start when A's block ends."""
    campaign_a, campaign_b = _plan_two_campaigns_on_one_mailbox(db_session, monkeypatch)
    step = EmailStructureStep.FOLLOW_UP_1
    a_times = [m.planned_for for m in _planned_by_step(db_session, campaign_a)[step]]
    b_times = [m.planned_for for m in _planned_by_step(db_session, campaign_b)[step]]
    thursday = MONDAY.replace(hour=9) + timedelta(days=3)
    assert a_times == [thursday + index * SEND_INTERVAL for index in range(3)]
    busy_until = a_times[-1] + SEND_INTERVAL + GRAPH_SEND_OVERHEAD  # last send + gap + overhead
    assert b_times == [busy_until, busy_until + SEND_INTERVAL]
    assert _local(b_times[0]) == "2026-12-17 09:01:40"  # NOT 09:00:00 on top of campaign A


def test_follow_ups_roll_to_the_next_day_when_the_mailbox_day_is_full(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a daily cap of 3 filled by A on Thursday, B's follow-ups go to Friday 09:00."""
    db_session.add_all(
        [
            Setting(key="sending.mailbox_daily_cap", value=3),
            Setting(key="sending.mailbox_hourly_cap", value=3),
        ]
    )
    db_session.flush()
    _, campaign_b = _plan_two_campaigns_on_one_mailbox(db_session, monkeypatch)
    b_times = [
        m.planned_for
        for m in _planned_by_step(db_session, campaign_b)[EmailStructureStep.FOLLOW_UP_1]
    ]
    assert [_local(t) for t in b_times] == ["2026-12-18 09:00:00", "2026-12-18 09:00:30"]


def test_slots_crossing_the_window_end_roll_to_next_business_day_and_match_the_scheduler(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Slots past 17:00 roll to 09:00 next day, and scheduler_tick schedules them in that order."""
    campaign = make_startable_campaign(db_session, leads=4)
    # First email 16:59:45: the second (17:00:15) crosses the window end and rolls to Tuesday.
    _pin_planner_clock(monkeypatch, MONDAY.replace(hour=16, minute=59, second=45))
    plan_messages(db_session, campaign, resolve_campaign_mailbox(db_session, campaign))
    first_emails = _planned_by_step(db_session, campaign)[EmailStructureStep.FIRST_EMAIL]
    assert [_local(message.planned_for) for message in first_emails] == [
        "2026-12-14 16:59:45",
        "2026-12-15 09:00:00",
        "2026-12-15 09:00:30",
        "2026-12-15 09:01:00",
    ]

    # Tuesday 09:00:45: three are due. The tick must schedule them in lead order, once each.
    campaign.status = CampaignStatus.RUNNING
    db_session.flush()
    tick_time = datetime(2026, 12, 15, 9, 0, 45, tzinfo=INDIA)
    monkeypatch.setattr(scheduler, "now", lambda: tick_time)
    result = scheduler.scheduler_tick(db_session)
    assert result.scheduled == 3

    db_session.expire_all()
    scheduled = [message.scheduled_for for message in first_emails[:3]]
    assert all(slot is not None for slot in scheduled)
    assert scheduled == sorted(scheduled)  # same order as the staggered plan
    assert len(set(scheduled)) == 3  # no duplicate slot
    assert first_emails[3].status is OutreachMessageStatus.PLANNED  # 09:01:00 is not due yet

    again = scheduler.scheduler_tick(db_session)  # idempotent: nothing is scheduled twice
    assert again.scheduled == 0
