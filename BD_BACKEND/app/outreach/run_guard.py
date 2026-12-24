"""Runtime safety guard: pause a running campaign whose sends fell behind, and tell the rep.

Needed because delays can push queued emails past the sending window or into another booking on the
same mailbox; sending them blindly would break the admin's window, and failing them would lose work.
scheduler.py and sending.py call delay_cause() and auto_pause() before an email may go out, and
campaign_control.py reuses the hold and notify helpers for pause and resume.
"""

import logging
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign, CampaignStatus
from app.core.clock import now
from app.core.models import User
from app.notifications.services import notify_campaign_paused
from app.outreach import pause_governance
from app.outreach.calendar import next_send_slot, parse_window_time
from app.outreach.contracts import DeferReason
from app.outreach.mailbox_busy import WAITING_STATUSES
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.settings import SendingLimits
from app.outreach.throttle import GRAPH_SEND_OVERHEAD, SEND_INTERVAL, SLOT_HORIZON

logger = logging.getLogger(__name__)

# Messages that a pause holds: waiting for a slot or a retry. A message in `sending` finishes.
HOLDABLE_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.DEFERRED,
)
# A message held back on purpose by a limit or the mailbox gate is waiting, not delayed: the
# limits of D-082/D-083 spread a batch over days and must not pause the campaign.
DELIBERATE_HOLDS: Final = frozenset(
    {
        DeferReason.DAILY_CAP,
        DeferReason.COMPANY_CAP,
        DeferReason.CONTACT_LIMIT,
        DeferReason.MIN_GAP,
        DeferReason.MAILBOX_NOT_APPROVED,
    }
)
# Lateness that is normal queueing: one scheduler tick plus one send gap. Beyond it a message that
# runs into a later booking of the same mailbox is a clash.
CLASH_DELAY_TOLERANCE: Final = SLOT_HORIZON + SEND_INTERVAL
AUTO_PAUSE_PREFIX: Final = "Paused automatically"
CLASH_REASON: Final = "Time clash with another scheduled follow-up/campaign on your mailbox"
# Keeps the alert title (also the email subject and body) within the 255-character column.
CAMPAIGN_NAME_LIMIT: Final = 60


class DelayCause(StrEnum):
    """Which runtime condition made the guard pause a campaign (stored in the audit event)."""

    WINDOW_OVERRUN = "window_overrun"
    MAILBOX_CLASH = "mailbox_clash"


def window_reason(limits: SendingLimits) -> str:
    """The rep-facing reason for a window overrun, naming the admin's window."""
    return (
        f"Sending window ({limits.window_start}-{limits.window_end}) ended before remaining "
        "emails could be sent"
    )


def _booked_by_another_campaign(
    db: Session, message: OutreachMessage, due_at: datetime, current: datetime
) -> bool:
    """True when another running campaign booked this mailbox for now, later than `due_at`.

    Only a booking made for a time after this message's own counts: the earlier booking has
    priority, so two campaigns never pause each other over one slot. The booking is `planned_for`,
    never `scheduled_for`: a slot the scheduler hands out while working through a queue is not a
    booking, or every backlog on a shared mailbox would look like a clash.
    """
    per_email = SEND_INTERVAL + GRAPH_SEND_OVERHEAD
    return bool(
        db.scalar(
            select(
                exists().where(
                    OutreachMessage.mailbox_id == message.mailbox_id,
                    OutreachMessage.campaign_id != message.campaign_id,
                    OutreachMessage.status.in_(WAITING_STATUSES),
                    Campaign.id == OutreachMessage.campaign_id,
                    Campaign.status == CampaignStatus.RUNNING,
                    OutreachMessage.planned_for > due_at,
                    OutreachMessage.planned_for > current - per_email,
                    OutreachMessage.planned_for < current + per_email,
                )
            )
        )
    )


def delay_cause(
    db: Session,
    message: OutreachMessage,
    due_at: datetime,
    zone: ZoneInfo,
    limits: SendingLimits,
    current: datetime,
) -> DelayCause | None:
    """Whether this message is now too late to send safely.

    Args:
        db: Open session (read only).
        message: The queued message about to be scheduled or sent.
        due_at: When it was meant to go: its planned time in the scheduler, its slot in the sender.
        zone: The recipient's zone, which defines the sending window (D-014).
        limits: The campaign's effective settings.
        current: The live clock reading.

    Returns:
        The first matching cause, or None when the message may go on to the normal limit checks.
    """
    # A technical retry (D-097) follows its own schedule, and a limit hold is intentional.
    if message.attempts or message.defer_reason in DELIBERATE_HOLDS:
        return None
    window_start = parse_window_time(limits.window_start)
    window_end = parse_window_time(limits.window_end)
    # Overrun: it was due inside a window, and the clock is now outside every window. A time that
    # was never inside one (for example after the admin narrowed the window) is only deferred.
    if (
        next_send_slot(current, zone, window_start, window_end) != current
        and due_at <= current
        and next_send_slot(due_at, zone, window_start, window_end) == due_at
    ):
        return DelayCause.WINDOW_OVERRUN
    # An hourly-cap wait is deliberate too: it can overrun the window, but is not a clash.
    if (
        message.defer_reason != DeferReason.HOURLY_CAP
        and current - due_at > CLASH_DELAY_TOLERANCE
        and _booked_by_another_campaign(db, message, due_at, current)
    ):
        return DelayCause.MAILBOX_CLASH
    return None


def hold_waiting_messages(db: Session, campaign_id: uuid.UUID) -> int:
    """Put every waiting message of the campaign on hold without a slot; returns how many."""
    return db.execute(
        update(OutreachMessage)
        .where(
            OutreachMessage.campaign_id == campaign_id,
            OutreachMessage.status.in_(HOLDABLE_STATUSES),
        )
        .values(status=OutreachMessageStatus.HELD, scheduled_for=None, defer_reason=None)
    ).rowcount


def notify_rep(
    db: Session, campaign: Campaign, status: str, reason: str, *, once: bool = False
) -> bool:
    """Alert the campaign owner (bell, and its email copy); a failure is only logged.

    The savepoint keeps a failed insert from undoing the pause it reports.

    Args:
        db: Open session; the caller commits.
        campaign: The paused campaign.
        status: Short status shown first, for example "Paused automatically".
        reason: Why, in words for the rep.
        once: Skip when the same alert is still unread (repeated Resume clicks).

    Returns:
        True when the rep has an alert for this.
    """
    title = (
        f"{status}: {campaign.name[:CAMPAIGN_NAME_LIMIT]}. {reason.rstrip('.')}. "
        "Select a new time slot to resume."
    )
    try:
        with db.begin_nested():
            notify_campaign_paused(db, campaign, title, once=once)
    except Exception as error:  # noqa: BLE001 - an alert must never break a pause or the worker
        logger.warning(
            "campaign pause alert failed: campaign %s, error=%s", campaign.id, type(error).__name__
        )
        return False
    return True


def auto_pause(
    db: Session,
    campaign_id: uuid.UUID,
    cause: DelayCause,
    limits: SendingLimits,
    *,
    skip_locked: bool = False,
) -> bool:
    """Move a running campaign to paused, hold its queue and alert the rep, exactly once.

    The campaign row lock plus the RUNNING check make the transition, and so the alert, happen for
    only one of several jobs that hit the guard together. No commit.

    Args:
        db: Open session; the caller owns the transaction.
        campaign_id: The campaign to pause.
        cause: The runtime condition that was hit.
        limits: The campaign's effective settings (for the window in the reason).
        skip_locked: The scheduler holds message rows, and a manual pause locks the campaign
            before those rows, so it must not wait here (deadlock).

    Returns:
        False when the row was locked by someone else (`skip_locked`); the message is judged again
        later. True when the campaign is no longer running, whether or not this call paused it.
    """
    campaign = db.scalar(
        select(Campaign)
        .where(Campaign.id == campaign_id)
        .with_for_update(skip_locked=skip_locked)
        .execution_options(populate_existing=True)
    )
    if campaign is None:
        return False
    if campaign.status != CampaignStatus.RUNNING:
        return True
    reason = window_reason(limits) if cause is DelayCause.WINDOW_OVERRUN else CLASH_REASON
    owner = db.get(User, campaign.owner_id)
    assert owner is not None  # RESTRICT parent of the campaign
    # Same pause session as a manual pause, so edits made while paused still need approval (T-253).
    # The owner stands in as `paused_by`; the reason text and the audit event say it was automatic.
    if pause_governance.live_session(db, campaign.id) is None:
        pause_governance.open_session(db, campaign, owner, f"{AUTO_PAUSE_PREFIX}: {reason}")
    held = hold_waiting_messages(db, campaign.id)
    campaign.status = CampaignStatus.PAUSED
    record(
        db,
        action=AuditAction.CAMPAIGN_PAUSED,
        actor_user_id=None,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"automatic": True, "cause": cause.value, "held_messages": held},
    )
    notify_rep(db, campaign, AUTO_PAUSE_PREFIX, reason)
    logger.info("campaign auto-paused: %s, cause=%s at %s", campaign.id, cause, now())
    return True
