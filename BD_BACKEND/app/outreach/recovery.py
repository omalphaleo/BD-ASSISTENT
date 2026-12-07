"""Recovery of messages stuck in `sending`: reset them, or finish them if the email exists (M5-A7).

Needed because a worker can die between the two phases of sending.py (after the claim is
committed, before the result is): the row would stay `sending` for ever. This periodic job finds
rows claimed more than STUCK_TIMEOUT ago and, for each (M5-A7 decision 4):
- if the email was already handed over (a stored copy exists), finishes the row as `sent` with the
  stored send time, the touch and `last_contacted_at`, so the recipient is never emailed twice;
- otherwise puts the row back to `scheduled` (its slot is already due), so the next dispatch sends
  it. A crash is not counted as an attempt: the sender never failed.
Rows another worker holds are skipped, not waited for. Running it twice changes nothing.
"""

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.core.clock import now
from app.core.clock_service import refresh_offset
from app.mail.senders import stored_send_result
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.sending import finalize_sent

logger = logging.getLogger(__name__)

# How long a claim may last before the row counts as stuck (a send takes seconds; M5-A7 decision 4).
STUCK_TIMEOUT: Final = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class RecoveryResult:
    """What one recovery run did (counts only).

    Attributes:
        reset: Rows put back to `scheduled` to be sent again.
        finished: Rows completed as `sent` because their email had already been stored.
    """

    reset: int = 0
    finished: int = 0


def recover_stuck(db: Session) -> RecoveryResult:
    """Reset or finish every message stuck in `sending` past the timeout, then commit.

    Args:
        db: Open session; this function owns the transaction and commits.

    Returns:
        How many rows were reset and how many were finished.
    """
    refresh_offset(db)
    cutoff = now() - STUCK_TIMEOUT
    stuck = db.scalars(
        select(OutreachMessage)
        .where(
            OutreachMessage.status == OutreachMessageStatus.SENDING,
            OutreachMessage.claimed_at.is_not(None),
            OutreachMessage.claimed_at < cutoff,
        )
        .with_for_update(skip_locked=True)
    ).all()
    reset = finished = 0
    for message in stuck:
        stored = stored_send_result(db, message)
        if stored is None:
            message.status = OutreachMessageStatus.SCHEDULED
            message.claimed_by = None
            message.claimed_at = None
            reset += 1
            continue
        campaign = db.get(Campaign, message.campaign_id)
        assert campaign is not None  # CASCADE parent of the queue row
        # The claim time is when this attempt started.
        assert message.claimed_at is not None  # a `sending` row always has it (table CHECK)
        finalize_sent(db, message, campaign, stored.sent_at, message.claimed_at)
        finished += 1
    db.commit()
    if reset or finished:
        logger.info("recover_stuck: reset=%d finished=%d", reset, finished)
    return RecoveryResult(reset=reset, finished=finished)
