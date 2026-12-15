"""Tests of the dashboard figures in app.notifications.dashboard on a real PostgreSQL (M5-A10).

Needed because D-102's activity page must count the right rows per figure, keep a rep to their
own campaigns while managers and admins see team totals (D-023), and follow the default-zone
calendar day (the same day as the daily cap) under the admin test clock. Data is synthetic;
the clock is frozen at noon IST on 2026-12-02 so "today" starts at 2026-12-01 18:30 UTC.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from factories.campaigns import make_reviewable_sequence
from factories.core import make_user
from factories.mail import (
    make_inbound_message,
    make_mail_thread,
    make_planned_messages,
    make_reply_classification,
)
from factories.outreach import freeze_clock_at
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, SequenceStatus
from app.core import clock
from app.core.models import User, UserRole
from app.mail.models import ReplyCategory
from app.notifications import dashboard
from app.notifications.schemas import DashboardScope
from app.outreach import limits
from app.outreach.models import OutreachMessage, OutreachMessageStatus

# Noon in Kolkata (UTC+5:30), the default zone: the local day began at 18:30 UTC the day before.
NOW = datetime(2026, 12, 2, 6, 30, tzinfo=UTC)
TODAY_START = datetime(2026, 12, 1, 18, 30, tzinfo=UTC)
ONE_MINUTE = timedelta(minutes=1)
DEFAULT_ZONE = ZoneInfo("Asia/Kolkata")


@pytest.fixture(autouse=True)
def frozen_clock() -> Iterator[None]:
    """Freeze core.clock.now() at NOW for each test and undo it afterwards."""
    freeze_clock_at(NOW)
    yield
    clock.reset_offset()


def _owner(db: Session, campaign: Campaign) -> User:
    """The rep who owns the campaign."""
    return db.get(User, campaign.owner_id)


def _mark_sent(message: OutreachMessage, when: datetime) -> None:
    """Make the queue row a sent email at `when` (a sent row needs a slot and a send time)."""
    message.status = OutreachMessageStatus.SENT
    message.scheduled_for = when
    message.sent_at = when


def test_sent_figures_follow_the_local_day(db_session: Session) -> None:
    """One minute after local midnight is today; one before it is yesterday, still in 7 days."""
    campaign, _, rows = make_planned_messages(db_session)
    _mark_sent(rows[0], TODAY_START + ONE_MINUTE)
    _mark_sent(rows[1], TODAY_START - ONE_MINUTE)
    # Just before the first of the seven local days (today minus six days): not counted.
    _mark_sent(rows[2], TODAY_START - timedelta(days=6) - ONE_MINUTE)
    db_session.flush()

    figures = dashboard.get_dashboard(db_session, _owner(db_session, campaign))

    assert (figures.sent_today, figures.sent_last_7_days) == (1, 2)


def test_today_matches_the_daily_cap_day(db_session: Session) -> None:
    """The dashboard day starts exactly where the daily cap's day starts (no drift)."""
    start, _ = limits._day_bounds(NOW, DEFAULT_ZONE)  # noqa: SLF001 - parity with the cap

    assert dashboard._day_start(NOW.astimezone(DEFAULT_ZONE).date(), DEFAULT_ZONE) == start  # noqa: SLF001
    assert start == TODAY_START


def test_the_admin_test_clock_moves_the_day(db_session: Session) -> None:
    """After the clock advances one day, an email sent "today" is no longer today's."""
    campaign, _, rows = make_planned_messages(db_session)
    _mark_sent(rows[0], NOW)
    db_session.flush()
    rep = _owner(db_session, campaign)
    assert dashboard.get_dashboard(db_session, rep).sent_today == 1

    clock.set_admin_offset(timedelta(days=1))
    figures = dashboard.get_dashboard(db_session, rep)

    assert (figures.sent_today, figures.sent_last_7_days) == (0, 1)


def test_failed_sends_are_a_live_count_of_failed_rows(db_session: Session) -> None:
    """Only rows that are `failed` count, whatever their age; other statuses do not."""
    campaign, _, rows = make_planned_messages(db_session)
    rows[0].status = OutreachMessageStatus.FAILED
    rows[0].attempts = 4
    rows[1].status = OutreachMessageStatus.CANCELLED
    db_session.flush()

    figures = dashboard.get_dashboard(db_session, _owner(db_session, campaign))

    assert figures.failed_sends == 1


def test_leads_awaiting_review_and_needing_attention(db_session: Session) -> None:
    """Ready and needs-attention sequences count; approved and rejected ones do not."""
    rep = make_user(db_session)
    first = make_reviewable_sequence(db_session, owner=rep, status=SequenceStatus.READY)
    campaign = _campaign_of(db_session, first)
    make_reviewable_sequence(db_session, campaign=campaign, status=SequenceStatus.NEEDS_ATTENTION)
    make_reviewable_sequence(db_session, campaign=campaign, status=SequenceStatus.APPROVED)
    make_reviewable_sequence(db_session, campaign=campaign, status=SequenceStatus.REJECTED)

    figures = dashboard.get_dashboard(db_session, rep)

    assert (figures.leads_awaiting_review, figures.leads_needing_attention) == (2, 1)


def _campaign_of(db: Session, sequence: object) -> Campaign:
    """The campaign a sequence belongs to (through its campaign lead)."""
    from app.campaigns.models import CampaignLead

    lead = db.get(CampaignLead, sequence.campaign_lead_id)
    return db.get(Campaign, lead.campaign_id)


def _plan_follow_up_for_yesterday(rows: list[OutreachMessage]) -> None:
    """Send step 1 two days ago and leave follow-up 1 planned for yesterday's local day."""
    _mark_sent(rows[0], TODAY_START - timedelta(days=2))
    rows[1].planned_for = TODAY_START - timedelta(hours=1)  # last minute-ish of yesterday


def test_a_follow_up_past_its_day_after_a_sent_first_email_counts(db_session: Session) -> None:
    """Step 1 sent and follow-up 1 still waiting after its planned day: one missed follow-up."""
    campaign, _, rows = make_planned_messages(db_session)
    _plan_follow_up_for_yesterday(rows)
    rows[1].status = OutreachMessageStatus.DEFERRED
    rows[1].defer_reason = "daily_cap"
    db_session.flush()

    figures = dashboard.get_dashboard(db_session, _owner(db_session, campaign))

    assert figures.follow_ups_past_due == 1


def test_a_follow_up_planned_today_is_not_past_due(db_session: Session) -> None:
    """A follow-up planned for later today has not missed its day yet."""
    campaign, _, rows = make_planned_messages(db_session)
    _plan_follow_up_for_yesterday(rows)
    rows[1].planned_for = TODAY_START + ONE_MINUTE
    db_session.flush()

    figures = dashboard.get_dashboard(db_session, _owner(db_session, campaign))

    assert figures.follow_ups_past_due == 0


def test_a_follow_up_before_the_first_email_was_sent_is_not_counted(db_session: Session) -> None:
    """Provisional dates of an unsent sequence must not inflate the figure."""
    campaign, _, rows = make_planned_messages(db_session)
    rows[1].planned_for = TODAY_START - timedelta(days=3)
    rows[2].planned_for = TODAY_START - timedelta(days=2)
    db_session.flush()

    figures = dashboard.get_dashboard(db_session, _owner(db_session, campaign))

    assert figures.follow_ups_past_due == 0


@pytest.mark.parametrize(
    "status",
    [OutreachMessageStatus.SENT, OutreachMessageStatus.CANCELLED, OutreachMessageStatus.FAILED],
)
def test_finished_follow_ups_are_not_missed(
    db_session: Session, status: OutreachMessageStatus
) -> None:
    """A follow-up that is sent, cancelled or failed is not "still waiting"."""
    campaign, _, rows = make_planned_messages(db_session)
    _plan_follow_up_for_yesterday(rows)
    rows[1].status = status
    rows[1].scheduled_for = TODAY_START - timedelta(hours=1)
    rows[1].sent_at = (
        TODAY_START - timedelta(hours=1) if status is OutreachMessageStatus.SENT else None
    )
    rows[1].attempts = 4 if status is OutreachMessageStatus.FAILED else 0
    db_session.flush()

    figures = dashboard.get_dashboard(db_session, _owner(db_session, campaign))

    assert figures.follow_ups_past_due == 0


def test_every_reply_category_is_listed_with_zero_by_default(db_session: Session) -> None:
    """With no replies all categories appear with a count of zero (M6 fills them in)."""
    rep = make_user(db_session)

    figures = dashboard.get_dashboard(db_session, rep)

    assert {item.category for item in figures.replies} == set(ReplyCategory)
    assert all(item.count == 0 for item in figures.replies)
    assert figures.replies_awaiting_handling == 0
    assert figures.unclear_replies == 0
    assert figures.missed_reply_follow_ups == 0


def test_replies_are_counted_per_category_in_the_visible_campaigns(db_session: Session) -> None:
    """Classified replies on the rep's campaign count; another rep's campaign does not."""
    campaign, _, _ = make_planned_messages(db_session)
    other_campaign, _, _ = make_planned_messages(db_session)
    for owned, category in (
        (campaign, ReplyCategory.NOT_NOW),
        (campaign, ReplyCategory.NOT_NOW),
        (other_campaign, ReplyCategory.INTERESTED),
    ):
        inbound = make_inbound_message(
            db_session, thread=make_mail_thread(db_session, campaign=owned)
        )
        make_reply_classification(db_session, inbound=inbound, category=category)

    rep_figures = dashboard.get_dashboard(db_session, _owner(db_session, campaign))
    team = make_user(db_session, role=UserRole.MANAGER)
    team_figures = dashboard.get_dashboard(db_session, team)

    rep_counts = {item.category: item.count for item in rep_figures.replies}
    team_counts = {item.category: item.count for item in team_figures.replies}
    assert (rep_counts[ReplyCategory.NOT_NOW], rep_counts[ReplyCategory.INTERESTED]) == (2, 0)
    assert (team_counts[ReplyCategory.NOT_NOW], team_counts[ReplyCategory.INTERESTED]) == (2, 1)


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_managers_and_admins_see_team_totals_and_a_rep_only_their_own(
    db_session: Session, role: UserRole
) -> None:
    """Two reps each sent one email today: a rep sees 1, a manager or admin sees 2."""
    campaign_a, _, rows_a = make_planned_messages(db_session)
    campaign_b, _, rows_b = make_planned_messages(db_session)
    _mark_sent(rows_a[0], NOW)
    _mark_sent(rows_b[0], NOW)
    db_session.flush()

    rep = dashboard.get_dashboard(db_session, _owner(db_session, campaign_a))
    viewer = make_user(db_session, role=role)
    team = dashboard.get_dashboard(db_session, viewer)

    assert (rep.scope, rep.sent_today) == (DashboardScope.OWN, 1)
    assert (team.scope, team.sent_today) == (DashboardScope.TEAM, 2)
