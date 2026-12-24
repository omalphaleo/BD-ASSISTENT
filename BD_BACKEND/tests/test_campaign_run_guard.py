"""Tests of slot-aware resume and the runtime delay guard, on a real PostgreSQL.

Needed so a resume never fires at once and a send that fell behind pauses its campaign instead of
failing or breaking the window; covers campaign_control.resume_campaign, run_guard.py and the two
places that call it (scheduler tick and send job). All data is synthetic, the clock is frozen.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from factories.campaigns import (
    make_campaign,
    make_campaign_lead,
    make_email_draft,
    make_email_sequence,
)
from factories.outreach import (
    freeze_clock_at,
    make_outreach_message,
    make_startable_campaign,
    start_campaign_at,
)
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.models import Campaign, CampaignStatus
from app.campaigns.pause_models import CampaignPauseSession, PauseSessionStatus
from app.content.models import EmailStructureStep
from app.core import clock
from app.core.models import ClockOffset, User
from app.notifications import services as notification_services
from app.notifications.models import Notification, NotificationType
from app.outreach import campaign_control as control
from app.outreach.models import Mailbox, OutreachMessage, OutreachMessageStatus
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import send_message

Status = OutreachMessageStatus
WORKER = "test-worker"


def _at(hour: int, minute: int = 0, *, day: int = 9) -> datetime:
    """A December 2026 wall-clock time in Kolkata (UTC+5:30), in UTC; the 9th is a Wednesday."""
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC) - timedelta(hours=5, minutes=30)


@pytest.fixture(autouse=True)
def _real_clock(db_session: Session) -> Iterator[None]:
    """Start with no saved test-clock offset and give the real clock back afterwards."""
    db_session.execute(delete(ClockOffset))
    yield
    clock.reset_offset()


def _rows(db: Session, campaign: Campaign) -> list[OutreachMessage]:
    """Every queue row of the campaign, earliest planned first."""
    return list(
        db.scalars(
            select(OutreachMessage)
            .where(OutreachMessage.campaign_id == campaign.id)
            .order_by(OutreachMessage.planned_for, OutreachMessage.id)
        )
    )


def _alerts(db: Session, campaign: Campaign) -> list[Notification]:
    """The pause alerts of the campaign."""
    return list(
        db.scalars(
            select(Notification).where(
                Notification.type == NotificationType.CAMPAIGN_AUTO_PAUSED,
                Notification.campaign_id == campaign.id,
            )
        )
    )


def _owner(db: Session, campaign: Campaign) -> User:
    """The campaign's rep."""
    return db.get(User, campaign.owner_id)


def _started(db: Session, moment: datetime, *, leads: int = 1) -> Campaign:
    """A running campaign whose first emails are due at `moment`, with the clock left there."""
    freeze_clock_at(moment)
    campaign = make_startable_campaign(db, leads=leads)
    start_campaign_at(db, campaign, moment)
    return campaign


def _paused(db: Session) -> Campaign:
    """A campaign started and manually paused on Wednesday morning."""
    campaign = _started(db, _at(9, 30))
    control.pause_campaign(db, _owner(db, campaign), campaign.id, pause_reason="Test pause")
    return campaign


def _book_follow_up(db: Session, mailbox_id: object, when: datetime) -> OutreachMessage:
    """Another running campaign's follow-up planned at `when` on the same mailbox."""
    other = make_campaign(db, status=CampaignStatus.RUNNING)
    lead = make_campaign_lead(db, campaign=other)
    draft = make_email_draft(
        db,
        sequence=make_email_sequence(db, campaign_lead=lead),
        step=EmailStructureStep.FOLLOW_UP_1,
    )
    return make_outreach_message(
        db, draft=draft, mailbox=db.get(Mailbox, mailbox_id), planned_for=when
    )


# --- resume ---


def test_resume_schedules_at_the_next_free_slot_not_at_once(db_session: Session) -> None:
    """Resume at 10:07: the campaign runs from the 10:15 slot and the result says so."""
    campaign = _paused(db_session)
    freeze_clock_at(_at(10, 7))
    result = control.resume_campaign(db_session, _owner(db_session, campaign), campaign.id)
    assert (result.status, result.scheduled_start_at) == (CampaignStatus.RUNNING, _at(10, 15))
    assert min(row.planned_for for row in _rows(db_session, campaign)) == _at(10, 15)


def test_resume_skips_a_slot_taken_by_another_campaign_follow_up(db_session: Session) -> None:
    """A follow-up booked at 10:15 on the mailbox pushes the resume to 10:30."""
    campaign = _paused(db_session)
    _book_follow_up(db_session, campaign.mailbox_id, _at(10, 15))
    freeze_clock_at(_at(10, 7))
    result = control.resume_campaign(db_session, _owner(db_session, campaign), campaign.id)
    assert result.scheduled_start_at == _at(10, 30)


def test_resume_without_a_slot_stays_paused_and_alerts_once(db_session: Session) -> None:
    """Resume at 18:00: still paused with the reason, one alert even after a second click."""
    campaign = _paused(db_session)
    owner = _owner(db_session, campaign)
    freeze_clock_at(_at(18, 0))
    first = control.resume_campaign(db_session, owner, campaign.id)
    second = control.resume_campaign(db_session, owner, campaign.id)
    assert (first.status, first.notified, first.resumed_messages) == (
        CampaignStatus.PAUSED,
        True,
        0,
    )
    assert "sending window" in first.reason and "2026-12-10" in first.reason
    assert second.reason == first.reason
    assert {row.status for row in _rows(db_session, campaign)} == {Status.HELD}
    session = db_session.scalar(select(CampaignPauseSession))
    assert session.status is PauseSessionStatus.OPEN  # governance state untouched
    (alert,) = _alerts(db_session, campaign)
    assert alert.user_id == owner.id and "Still paused" in alert.title


# --- runtime guard ---


def test_tick_after_the_window_pauses_the_campaign(db_session: Session) -> None:
    """An email due at 16:59 and reached at 17:05 pauses the campaign; nothing fails."""
    campaign = _started(db_session, _at(16, 59))
    freeze_clock_at(_at(17, 5))
    result = scheduler_tick(db_session)
    assert (result.auto_paused, result.scheduled) == (1, 0)
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.PAUSED
    assert {row.status for row in _rows(db_session, campaign)} == {Status.HELD}
    (alert,) = _alerts(db_session, campaign)
    assert "Paused automatically" in alert.title
    assert "Sending window (09:00-17:00) ended" in alert.title
    session = db_session.scalar(select(CampaignPauseSession))
    assert session.pause_reason.startswith("Paused automatically: Sending window")


def test_send_job_after_the_window_holds_the_email_and_pauses(db_session: Session) -> None:
    """A slot given at 16:59 but run at 17:05 is not sent; the campaign pauses."""
    campaign = _started(db_session, _at(16, 59))
    scheduler_tick(db_session)
    first = _rows(db_session, campaign)[0]
    assert first.status is Status.SCHEDULED
    freeze_clock_at(_at(17, 5))
    run = send_message(db_session, first.id, WORKER)
    assert (run.claimed, run.outcome) == (True, None)
    db_session.refresh(campaign)
    db_session.refresh(first)
    assert (campaign.status, first.status) == (CampaignStatus.PAUSED, Status.HELD)
    assert len(_alerts(db_session, campaign)) == 1


def test_running_late_into_another_booking_pauses_with_a_clash(db_session: Session) -> None:
    """Due 10:00, reached 10:10 when another campaign's follow-up is booked: pause, other runs."""
    campaign = _started(db_session, _at(10, 0))
    other = _book_follow_up(db_session, campaign.mailbox_id, _at(10, 10))
    freeze_clock_at(_at(10, 10))
    scheduler_tick(db_session)
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.PAUSED
    (alert,) = _alerts(db_session, campaign)
    assert "Time clash with another scheduled follow-up/campaign" in alert.title
    assert db_session.get(Campaign, other.campaign_id).status is CampaignStatus.RUNNING


def test_running_late_with_a_free_mailbox_still_sends(db_session: Session) -> None:
    """Lateness alone inside the window is no clash: the email is scheduled."""
    campaign = _started(db_session, _at(10, 0))
    freeze_clock_at(_at(10, 10))
    result = scheduler_tick(db_session)
    assert (result.auto_paused, result.scheduled) == (0, 1)
    assert _alerts(db_session, campaign) == []


def test_a_slot_the_tick_just_handed_out_is_not_a_clash(db_session: Session) -> None:
    """A late email next to another campaign's dispatched (not booked) slot is not paused."""
    campaign = _started(db_session, _at(10, 0))
    other = _book_follow_up(db_session, campaign.mailbox_id, _at(8, 0, day=8))
    other.status, other.scheduled_for = Status.SCHEDULED, _at(10, 10)
    db_session.flush()
    freeze_clock_at(_at(10, 10))
    assert scheduler_tick(db_session).auto_paused == 0


def test_a_daily_cap_wait_is_not_an_overrun(db_session: Session) -> None:
    """A row held back by the daily cap is deferred as before, never auto-paused."""
    campaign = _started(db_session, _at(16, 59))
    for row in _rows(db_session, campaign):
        row.status, row.defer_reason = Status.DEFERRED, "daily_cap"
    db_session.flush()
    freeze_clock_at(_at(17, 5))
    assert scheduler_tick(db_session).auto_paused == 0
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.RUNNING


def test_several_jobs_hitting_the_guard_alert_once(db_session: Session) -> None:
    """Two send jobs and a later tick past the window: one transition, one alert, one audit."""
    campaign = _started(db_session, _at(16, 58), leads=2)
    scheduler_tick(db_session)
    firsts = _rows(db_session, campaign)[:2]
    for row in firsts:  # both jobs hold a due slot
        row.status, row.scheduled_for = Status.SCHEDULED, _at(16, 58)
    db_session.commit()
    freeze_clock_at(_at(17, 5))
    for row in firsts:
        send_message(db_session, row.id, WORKER)
    scheduler_tick(db_session)
    assert len(_alerts(db_session, campaign)) == 1
    audits = db_session.scalars(select(AuditLog).where(AuditLog.action == "campaign.paused")).all()
    assert [audit.summary["cause"] for audit in audits] == ["window_overrun"]
    assert {row.status for row in _rows(db_session, campaign)} == {Status.HELD}


def test_a_failing_alert_does_not_undo_the_pause(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The alert insert raising is only logged: the campaign is still paused and held."""

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("alert store down")

    monkeypatch.setattr(notification_services, "notify", _boom)
    campaign = _started(db_session, _at(16, 59))
    freeze_clock_at(_at(17, 5))
    scheduler_tick(db_session)
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.PAUSED
    assert _alerts(db_session, campaign) == []
