"""Dashboard figures: the simple activity page of D-102 (M5-A10).

Needed so a rep sees own numbers and a manager or admin sees team totals (D-023, Q-REPORT-03):
emails sent, leads awaiting review, failed sends, follow-ups past their due day and replies by
category. Read-only counts; the role only decides the owner filter (a rep is limited to own
campaigns, managers and admins see all). It sits above outreach and mail, so it may read their
models; outreach must never import it (guard: tests/test_m5_imports.py). Time comes from
core.clock.now(), so the admin test clock moves the figures too.
"""

from datetime import date, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, exists, func, select
from sqlalchemy.orm import Session, aliased

from app.campaigns.models import (
    Campaign,
    CampaignLead,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.core.models import User, UserRole
from app.mail.models import InboundMessage, MailThread, ReplyCategory, ReplyClassification
from app.notifications.models import SlaReminder
from app.notifications.schemas import DashboardResponse, DashboardScope, ReplyCount
from app.outreach.calendar import load_zone, local_to_utc
from app.outreach.limits import MIDNIGHT
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.settings import read_default_timezone

# "Last 7 days" is a rolling window of calendar days that includes today (M5-A10 decision 3).
WINDOW_DAYS: Final = 7
# Follow-ups that still wait for their slot; sent, failed and cancelled ones are not "missed".
OPEN_FOLLOW_UP_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.DEFERRED,
    OutreachMessageStatus.HELD,
)
FOLLOW_UP_STEPS: Final = (EmailStructureStep.FOLLOW_UP_1, EmailStructureStep.FOLLOW_UP_2)
# Sequences the rep has to review, in the review queue (D-090, D-091).
AWAITING_REVIEW_STATUSES: Final = (SequenceStatus.READY, SequenceStatus.NEEDS_ATTENTION)


def _day_start(day: date, zone: ZoneInfo) -> datetime:
    """UTC instant of local midnight on `day`.

    Same primitive as the daily cap's day (outreach/limits.py `_day_bounds`); a test asserts the
    two agree so the dashboard "today" can never drift from the cap's "today".
    """
    return local_to_utc(day, MIDNIGHT, zone)


def _scope_for(actor: User) -> DashboardScope:
    """A rep's figures are their own; a manager or admin sees team totals (D-023)."""
    return (
        DashboardScope.TEAM
        if actor.role in (UserRole.MANAGER, UserRole.ADMIN)
        else DashboardScope.OWN
    )


def _owner_filter(actor: User, scope: DashboardScope) -> ColumnElement[bool]:
    """Condition on `campaigns.owner_id`: own campaigns for a rep, no limit for the team view."""
    if scope is DashboardScope.TEAM:
        return Campaign.owner_id.is_not(None)  # always true: owner_id is NOT NULL
    return Campaign.owner_id == actor.id


def _count_sent(db: Session, owner: ColumnElement[bool], start: datetime, end: datetime) -> int:
    """Emails sent with `start <= sent_at < end` in the visible campaigns."""
    return (
        db.scalar(
            select(func.count())
            .select_from(OutreachMessage)
            .join(Campaign, Campaign.id == OutreachMessage.campaign_id)
            .where(
                owner,
                OutreachMessage.status == OutreachMessageStatus.SENT,
                OutreachMessage.sent_at >= start,
                OutreachMessage.sent_at < end,
            )
        )
        or 0
    )


def _count_failed(db: Session, owner: ColumnElement[bool]) -> int:
    """Queue rows that are `failed` right now (the action list, not a period figure)."""
    return (
        db.scalar(
            select(func.count())
            .select_from(OutreachMessage)
            .join(Campaign, Campaign.id == OutreachMessage.campaign_id)
            .where(owner, OutreachMessage.status == OutreachMessageStatus.FAILED)
        )
        or 0
    )


def _count_sequences(
    db: Session, owner: ColumnElement[bool], statuses: tuple[SequenceStatus, ...]
) -> int:
    """Sequences of the visible campaigns whose status is one of `statuses`."""
    return (
        db.scalar(
            select(func.count())
            .select_from(EmailSequence)
            .join(CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id)
            .join(Campaign, Campaign.id == CampaignLead.campaign_id)
            .where(owner, EmailSequence.status.in_(statuses))
        )
        or 0
    )


def _count_follow_ups_past_due(
    db: Session, owner: ColumnElement[bool], today_start: datetime
) -> int:
    """Follow-ups that waited past their planned local day with the first email already sent.

    The first email must be sent because step 2 and 3 carry only a provisional date until the
    scheduler recomputes it from the real send (M5-A4/A5); counting earlier would inflate this.
    """
    first_draft = aliased(EmailDraft)
    first_message = aliased(OutreachMessage)
    first_email_sent = exists().where(
        and_(
            first_draft.sequence_id == EmailDraft.sequence_id,
            first_draft.step == EmailStructureStep.FIRST_EMAIL,
            first_message.draft_id == first_draft.id,
            first_message.status == OutreachMessageStatus.SENT,
        )
    )
    return (
        db.scalar(
            select(func.count())
            .select_from(OutreachMessage)
            .join(Campaign, Campaign.id == OutreachMessage.campaign_id)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                owner,
                EmailDraft.step.in_(FOLLOW_UP_STEPS),
                OutreachMessage.status.in_(OPEN_FOLLOW_UP_STATUSES),
                OutreachMessage.planned_for < today_start,
                first_email_sent,
            )
        )
        or 0
    )


def _reply_counts(db: Session, owner: ColumnElement[bool]) -> list[ReplyCount]:
    """Replies per category in the visible campaigns, every category listed (zero if none)."""
    rows = db.execute(
        select(ReplyClassification.category, func.count())
        .join(InboundMessage, InboundMessage.id == ReplyClassification.inbound_message_id)
        .join(MailThread, MailThread.id == InboundMessage.thread_id)
        .join(Campaign, Campaign.id == MailThread.campaign_id)
        .where(owner)
        .group_by(ReplyClassification.category)
    ).all()
    found = {category: count for category, count in rows}
    return [
        ReplyCount(category=category, count=found.get(category, 0)) for category in ReplyCategory
    ]


def _replies_awaiting_handling(db: Session, owner: ColumnElement[bool]) -> int:
    """Count unhandled actionable replies in the campaigns visible to the actor."""
    return (
        db.scalar(
            select(func.count())
            .select_from(ReplyClassification)
            .join(InboundMessage, InboundMessage.id == ReplyClassification.inbound_message_id)
            .join(MailThread, MailThread.id == InboundMessage.thread_id)
            .join(Campaign, Campaign.id == MailThread.campaign_id)
            .where(
                owner,
                ReplyClassification.handled_at.is_(None),
                ReplyClassification.category != ReplyCategory.OUT_OF_OFFICE,
            )
        )
        or 0
    )


def _unclear_replies(db: Session, owner: ColumnElement[bool]) -> int:
    """Count unclear and unclassified replies in the campaigns visible to the actor."""
    return (
        db.scalar(
            select(func.count())
            .select_from(ReplyClassification)
            .join(InboundMessage, InboundMessage.id == ReplyClassification.inbound_message_id)
            .join(MailThread, MailThread.id == InboundMessage.thread_id)
            .join(Campaign, Campaign.id == MailThread.campaign_id)
            .where(
                owner,
                ReplyClassification.category.in_(
                    (ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED)
                ),
            )
        )
        or 0
    )


def _missed_reply_follow_ups(db: Session, owner: ColumnElement[bool], current: datetime) -> int:
    """Count open SLA clocks past due for replies in visible campaigns."""
    return (
        db.scalar(
            select(func.count())
            .select_from(SlaReminder)
            .join(InboundMessage, InboundMessage.id == SlaReminder.inbound_message_id)
            .join(MailThread, MailThread.id == InboundMessage.thread_id)
            .join(Campaign, Campaign.id == MailThread.campaign_id)
            .where(owner, SlaReminder.handled_at.is_(None), SlaReminder.due_at < current)
        )
        or 0
    )


def get_dashboard(db: Session, actor: User) -> DashboardResponse:
    """The activity figures for the actor: own campaigns for a rep, all for a manager or admin.

    Args:
        db: Open session (read only).
        actor: The signed-in user; the caller has already checked VIEW_DASHBOARD.

    Returns:
        The figures as of `core.clock.now()`.
    """
    current = now()
    zone = load_zone(read_default_timezone(db))
    today = current.astimezone(zone).date()
    today_start = _day_start(today, zone)
    tomorrow_start = _day_start(today + timedelta(days=1), zone)
    window_start = _day_start(today - timedelta(days=WINDOW_DAYS - 1), zone)

    scope = _scope_for(actor)
    owner = _owner_filter(actor, scope)
    return DashboardResponse(
        scope=scope,
        as_of=current,
        sent_today=_count_sent(db, owner, today_start, tomorrow_start),
        sent_last_7_days=_count_sent(db, owner, window_start, tomorrow_start),
        failed_sends=_count_failed(db, owner),
        leads_awaiting_review=_count_sequences(db, owner, AWAITING_REVIEW_STATUSES),
        leads_needing_attention=_count_sequences(db, owner, (SequenceStatus.NEEDS_ATTENTION,)),
        follow_ups_past_due=_count_follow_ups_past_due(db, owner, today_start),
        replies=_reply_counts(db, owner),
        replies_awaiting_handling=_replies_awaiting_handling(db, owner),
        unclear_replies=_unclear_replies(db, owner),
        missed_reply_follow_ups=_missed_reply_follow_ups(db, owner, current),
    )
