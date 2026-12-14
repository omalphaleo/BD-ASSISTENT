"""Tests of start, pause, resume and the completion estimate on a real PostgreSQL (M5-A4).

Needed because these four actions are how a rep turns an approved campaign into queued mail and
controls it (D-015, D-083, D-091): only the owning rep may start, pause or resume (managers and
admins read only), every state change is guarded and audited without recipient data, a pause holds
waiting messages and a resume never plans one earlier than now. Data is synthetic.
"""

from datetime import timedelta

import pytest
from factories.campaigns import make_campaign
from factories.core import make_user
from factories.outreach import make_mailbox, make_startable_campaign
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.campaigns.pause_models import CampaignPauseSession, PauseSessionStatus
from app.campaigns.services import CampaignNotFoundError
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError
from app.leads.models import PersonEmail
from app.outreach import campaign_control as control
from app.outreach.campaign_control import (
    ApprovalsIncompleteError,
    CampaignStateError,
    NoPlannableLeadsError,
    business_days_to_send,
    daily_send_capacity,
)
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.planning import NoMailboxError
from app.outreach.settings import SendingLimits


def _messages(db: Session, campaign: Campaign) -> list[OutreachMessage]:
    """Every queue row of the campaign."""
    return list(
        db.scalars(select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id))
    )


def _audit(db: Session, action: str) -> list[AuditLog]:
    """Audit rows of one action."""
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def _owner(db: Session, campaign: Campaign):
    """The campaign's owning rep."""
    return db.get(User, campaign.owner_id)


def _by_step(db: Session, campaign: Campaign) -> dict[EmailStructureStep, OutreachMessage]:
    """The campaign's queue rows keyed by email step (one lead only)."""
    return {db.get(EmailDraft, m.draft_id).step: m for m in _messages(db, campaign)}


def _started(db: Session) -> tuple[Campaign, object]:
    """A started single-lead campaign and its owner."""
    campaign = make_startable_campaign(db)
    owner = _owner(db, campaign)
    control.start_campaign(db, owner, campaign.id)
    return campaign, owner


# --- start ---


def test_start_plans_messages_and_sets_the_campaign_running(db_session: Session) -> None:
    """Start creates three planned rows, stores the mailbox, runs the campaign and audits it."""
    campaign = make_startable_campaign(db_session)
    owner = _owner(db_session, campaign)
    result = control.start_campaign(db_session, owner, campaign.id, ip_address="203.0.113.5")
    assert (result.status, result.planned_leads, result.created_messages, result.skipped) == (
        CampaignStatus.RUNNING,
        1,
        3,
        {},
    )
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.RUNNING
    assert campaign.mailbox_id is not None
    assert len(_messages(db_session, campaign)) == 3
    row = _audit(db_session, "campaign.started")[0]
    assert row.object_id == str(campaign.id)
    assert "@" not in str(row.summary)  # ids and counts only, never an address


def test_start_requires_an_approved_campaign(db_session: Session) -> None:
    """A campaign that is not approved (here still a draft) cannot start; nothing is queued."""
    owner = make_user(db_session)
    campaign = make_campaign(db_session, owner=owner)
    with pytest.raises(CampaignStateError):
        control.start_campaign(db_session, owner, campaign.id)
    assert _messages(db_session, campaign) == []


def test_a_second_start_is_refused_and_adds_nothing(db_session: Session) -> None:
    """Start on a running campaign is refused (idempotent): no new rows, no second audit row."""
    campaign, owner = _started(db_session)
    with pytest.raises(CampaignStateError):
        control.start_campaign(db_session, owner, campaign.id)
    assert len(_messages(db_session, campaign)) == 3
    assert len(_audit(db_session, "campaign.started")) == 1


def test_start_refuses_when_no_lead_can_be_planned_and_changes_nothing(
    db_session: Session,
) -> None:
    """With every lead skipped the campaign stays approved and the skip reasons are returned."""
    campaign = make_startable_campaign(db_session)
    owner = _owner(db_session, campaign)
    for email in db_session.scalars(select(PersonEmail)):
        email.is_invalid = True
    db_session.flush()
    with pytest.raises(NoPlannableLeadsError) as error:
        control.start_campaign(db_session, owner, campaign.id)
    assert error.value.skipped == {"no_usable_email": 1}
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.APPROVED
    assert _messages(db_session, campaign) == []
    assert _audit(db_session, "campaign.started") == []


def test_start_refuses_while_an_active_lead_is_not_approved(db_session: Session) -> None:
    """A Ready lead next to an approved one blocks the start; nothing is planned (T-371)."""
    campaign = make_startable_campaign(db_session, leads=2)
    owner = _owner(db_session, campaign)
    sequence = db_session.scalars(
        select(EmailSequence)
        .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
        .where(CampaignLead.campaign_id == campaign.id)
        .limit(1)
    ).one()
    sequence.status = SequenceStatus.READY
    db_session.flush()
    with pytest.raises(ApprovalsIncompleteError):
        control.start_campaign(db_session, owner, campaign.id)
    assert _messages(db_session, campaign) == []
    sequence.status = SequenceStatus.APPROVED
    db_session.flush()
    control.start_campaign(db_session, owner, campaign.id)  # all approved: now allowed


def test_start_refuses_while_a_pause_approval_is_open(db_session: Session) -> None:
    """A live pause session (unapproved special changes) blocks the start (T-371)."""
    campaign = make_startable_campaign(db_session)
    owner = _owner(db_session, campaign)
    db_session.add(
        CampaignPauseSession(
            campaign_id=campaign.id,
            pause_reason="Synthetic reason",
            paused_by_id=owner.id,
            paused_at=now(),
            status=PauseSessionStatus.SUBMITTED,
        )
    )
    db_session.flush()
    with pytest.raises(ApprovalsIncompleteError):
        control.start_campaign(db_session, owner, campaign.id)
    assert _messages(db_session, campaign) == []


def test_start_without_a_mailbox_is_refused(db_session: Session) -> None:
    """A rep with no active mailbox cannot start (decision 5)."""
    campaign = make_startable_campaign(db_session, with_mailbox=False)
    with pytest.raises(NoMailboxError):
        control.start_campaign(db_session, _owner(db_session, campaign), campaign.id)


def test_a_manager_cannot_operate_a_campaign(db_session: Session) -> None:
    """Start, pause and resume are closed to a manager (decision 3, D-021): PermissionDenied."""
    campaign = make_startable_campaign(db_session)
    manager = make_user(db_session, role=UserRole.MANAGER)
    for action in (control.start_campaign, control.resume_campaign):
        with pytest.raises(PermissionDeniedError):
            action(db_session, manager, campaign.id)
    with pytest.raises(PermissionDeniedError):
        control.pause_campaign(db_session, manager, campaign.id, pause_reason="Test pause")


def test_an_admin_cannot_start_a_campaign(db_session: Session) -> None:
    """Start stays owner-rep only: an admin gets PermissionDenied (T-337)."""
    campaign = make_startable_campaign(db_session)
    admin = make_user(db_session, role=UserRole.ADMIN)
    with pytest.raises(PermissionDeniedError):
        control.start_campaign(db_session, admin, campaign.id)


def test_an_admin_can_pause_and_resume_another_reps_campaign(db_session: Session) -> None:
    """An admin pauses and resumes a rep's campaign; both audit rows name the admin (T-337)."""
    campaign, _ = _started(db_session)
    admin = make_user(db_session, role=UserRole.ADMIN)
    assert (
        control.pause_campaign(db_session, admin, campaign.id, pause_reason="Test pause").status
        is CampaignStatus.PAUSED
    )
    assert control.resume_campaign(db_session, admin, campaign.id).status is CampaignStatus.RUNNING
    for action in ("campaign.paused", "campaign.resumed"):
        assert [row.actor_user_id for row in _audit(db_session, action)] == [admin.id]


def test_another_rep_cannot_see_or_operate_the_campaign(db_session: Session) -> None:
    """A rep who is not the owner gets 'not found', never a hint that the campaign exists."""
    campaign = make_startable_campaign(db_session)
    with pytest.raises(CampaignNotFoundError):
        control.start_campaign(db_session, make_user(db_session), campaign.id)


# --- pause ---


def test_pause_holds_waiting_messages_and_clears_their_slot(db_session: Session) -> None:
    """Planned, scheduled and deferred rows become held without slot or reason; sent and
    sending rows are untouched."""
    campaign, owner = _started(db_session)
    rows = _by_step(db_session, campaign)
    first, second, third = (rows[s] for s in EmailStructureStep)
    first.status, first.scheduled_for = OutreachMessageStatus.SCHEDULED, now()
    second.status, second.defer_reason = OutreachMessageStatus.DEFERRED, "daily_cap"
    third.status = OutreachMessageStatus.PLANNED
    db_session.flush()
    extra = make_startable_campaign(db_session)  # another campaign must not be touched
    control.start_campaign(db_session, _owner(db_session, extra), extra.id)
    result = control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    assert (result.status, result.held_messages) == (CampaignStatus.PAUSED, 3)
    for row in (first, second, third):
        db_session.refresh(row)
        assert (row.status, row.scheduled_for, row.defer_reason) == (
            OutreachMessageStatus.HELD,
            None,
            None,
        )
    assert {m.status for m in _messages(db_session, extra)} == {OutreachMessageStatus.PLANNED}
    assert len(_audit(db_session, "campaign.paused")) == 1


def test_pause_leaves_a_sending_message_alone(db_session: Session) -> None:
    """A message a worker already claimed finishes normally (only waiting rows are held)."""
    campaign, owner = _started(db_session)
    sending = _by_step(db_session, campaign)[EmailStructureStep.FIRST_EMAIL]
    sending.status, sending.scheduled_for = OutreachMessageStatus.SENDING, now()
    sending.claimed_by, sending.claimed_at = "worker-1", now()
    db_session.flush()
    result = control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    assert result.held_messages == 2
    db_session.refresh(sending)
    assert sending.status is OutreachMessageStatus.SENDING


def test_pause_needs_a_running_campaign(db_session: Session) -> None:
    """Pausing an approved or an already paused campaign is refused."""
    campaign = make_startable_campaign(db_session)
    owner = _owner(db_session, campaign)
    with pytest.raises(CampaignStateError):
        control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    control.start_campaign(db_session, owner, campaign.id)
    control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    with pytest.raises(CampaignStateError):
        control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")


# --- resume ---


def test_resume_plans_held_messages_again_from_now(db_session: Session) -> None:
    """Step 1 returns at the current time; follow-ups are never planned earlier than now."""
    campaign, owner = _started(db_session)
    control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    before = now()
    result = control.resume_campaign(db_session, owner, campaign.id)
    assert (result.status, result.resumed_messages) == (CampaignStatus.RUNNING, 3)
    rows = _by_step(db_session, campaign)
    assert {r.status for r in rows.values()} == {OutreachMessageStatus.PLANNED}
    assert all(r.scheduled_for is None for r in rows.values())
    assert all(r.planned_for >= before for r in rows.values())
    assert (
        rows[EmailStructureStep.FOLLOW_UP_1].planned_for
        < rows[EmailStructureStep.FOLLOW_UP_2].planned_for
    )
    assert len(_audit(db_session, "campaign.resumed")) == 1


def test_resume_counts_follow_ups_from_the_real_send_of_step_one(db_session: Session) -> None:
    """After step 1 was sent long ago, an overdue follow-up resumes at now, not in the past."""
    campaign, owner = _started(db_session)
    rows = _by_step(db_session, campaign)
    first = rows[EmailStructureStep.FIRST_EMAIL]
    long_ago = now() - timedelta(days=30)
    first.status, first.scheduled_for, first.sent_at = (
        OutreachMessageStatus.SENT,
        long_ago,
        long_ago,
    )
    db_session.flush()
    control.pause_campaign(db_session, owner, campaign.id, pause_reason="Test pause")
    before = now()
    result = control.resume_campaign(db_session, owner, campaign.id)
    assert result.resumed_messages == 2  # the sent row is not touched
    db_session.refresh(first)
    assert first.status is OutreachMessageStatus.SENT
    for step in (EmailStructureStep.FOLLOW_UP_1, EmailStructureStep.FOLLOW_UP_2):
        db_session.refresh(rows[step])
        assert rows[step].planned_for >= before


def test_resume_needs_a_paused_campaign(db_session: Session) -> None:
    """Resuming a running campaign is refused and creates nothing."""
    campaign, owner = _started(db_session)
    with pytest.raises(CampaignStateError):
        control.resume_campaign(db_session, owner, campaign.id)
    assert _audit(db_session, "campaign.resumed") == []


# --- estimate ---


def _limits(**changes: object) -> SendingLimits:
    """Default sending limits with some fields changed."""
    base = dict(
        mailbox_daily_cap=30,
        mailbox_hourly_cap=8,
        person_contact_limit=3,
        min_gap_business_days=2,
        company_daily_cap=2,
        cooling_off_days=90,
        window_start="09:00",
        window_end="17:00",
    )
    return SendingLimits(**{**base, **changes})  # type: ignore[arg-type]


def test_daily_capacity_is_the_smaller_of_the_daily_and_hourly_limits() -> None:
    """8 per hour over an 8-hour window is 64, so the daily cap of 30 is the limit; a low hourly
    cap or a short window can be the limit instead."""
    assert daily_send_capacity(_limits()) == 30
    assert daily_send_capacity(_limits(mailbox_hourly_cap=2)) == 16
    assert daily_send_capacity(_limits(window_start="09:00", window_end="11:30")) == 16


def test_business_days_to_send_honours_the_daily_and_company_caps() -> None:
    """65 single leads at 30 a day need 3 days; one company of 5 with a cap of 2 needs 3 days."""
    assert business_days_to_send([1] * 65, 30, 2) == 3
    assert business_days_to_send([5], 30, 2) == 3
    assert business_days_to_send([], 30, 2) == 0
    assert business_days_to_send([1, 1, 1], 1, 2) == 3


@pytest.mark.usefixtures("on_a_wednesday")
def test_estimate_for_an_approved_campaign(db_session: Session) -> None:
    """Estimate counts approved leads and ends 12 calendar days after a 1-day batch ("0,3,7")."""
    campaign = make_startable_campaign(db_session, leads=3)
    owner = _owner(db_session, campaign)
    estimate = control.estimate_campaign(db_session, owner, campaign.id)
    assert estimate.status is CampaignStatus.APPROVED
    assert (estimate.remaining_first_emails, estimate.first_email_business_days) == (3, 1)
    assert estimate.daily_capacity == 30
    assert estimate.estimated_end_date > estimate.estimated_first_email_end
    assert estimate.sequence_calendar_days == 12  # +3 days, then +7 more, weekends to Monday
    # Day 0, 3, 10 spans more than one week, so the D-029 one-week flag is raised by default.
    assert control.WARNING_ONE_WEEK_UNREACHABLE in estimate.warnings
    assert estimate.target_met is None
    assert control.ASSUMPTION_IGNORES_OTHER_CAMPAIGNS in estimate.assumptions


def test_estimate_warns_when_the_target_date_cannot_be_met(db_session: Session) -> None:
    """A target earlier than the estimated end flags target_not_met; a later one is met."""
    campaign = make_startable_campaign(db_session)
    owner = _owner(db_session, campaign)
    campaign.target_completion_date = now().date()
    db_session.flush()
    missed = control.estimate_campaign(db_session, owner, campaign.id)
    assert missed.target_met is False and control.WARNING_TARGET_NOT_MET in missed.warnings
    campaign.target_completion_date = now().date() + timedelta(days=60)
    db_session.flush()
    assert control.estimate_campaign(db_session, owner, campaign.id).target_met is True


def test_estimate_for_a_running_campaign_counts_unsent_first_emails(db_session: Session) -> None:
    """After start, only first emails still waiting are counted."""
    campaign, owner = _started(db_session)
    assert control.estimate_campaign(db_session, owner, campaign.id).remaining_first_emails == 1
    first = _by_step(db_session, campaign)[EmailStructureStep.FIRST_EMAIL]
    first.status, first.scheduled_for, first.sent_at = (
        OutreachMessageStatus.SENT,
        now(),
        now(),
    )
    db_session.flush()
    after = control.estimate_campaign(db_session, owner, campaign.id)
    assert after.remaining_first_emails == 0
    assert after.estimated_end_date is not None  # counted from the real send of step 1


def test_estimate_is_read_only_for_a_manager_and_hidden_from_another_rep(
    db_session: Session,
) -> None:
    """A manager or admin may read any campaign's estimate; another rep gets 'not found'."""
    campaign = make_startable_campaign(db_session)
    for role in (UserRole.MANAGER, UserRole.ADMIN):
        viewer = make_user(db_session, role=role)
        assert (
            control.estimate_campaign(db_session, viewer, campaign.id).remaining_first_emails == 1
        )
    with pytest.raises(CampaignNotFoundError):
        control.estimate_campaign(db_session, make_user(db_session), campaign.id)


def test_estimate_refuses_a_draft_campaign(db_session: Session) -> None:
    """Only approved, running and paused campaigns have an estimate."""
    owner = make_user(db_session)
    campaign = make_campaign(db_session, owner=owner)
    make_mailbox(db_session, owner=owner)
    with pytest.raises(CampaignStateError):
        control.estimate_campaign(db_session, owner, campaign.id)
