"""Recovery of messages stuck in `sending`: reset them or finish them if sent (M5-A7, M7-A5).

Needed because a worker can die between the two phases of sending.py (after the claim is
committed, before the result is): the row would stay `sending` for ever. This periodic job finds
rows claimed more than STUCK_TIMEOUT ago and asks `senders.recovery_verdict` what became of each
(M5-A7 decision 4, M7-A5 decisions T-511 to T-514):
- the email was already handed over (a stored copy, or Microsoft has it as sent): the row is
  finished as `sent` with the real send time, the touch and `last_contacted_at`, so the recipient
  is never emailed twice;
- nothing was handed over, or a Graph draft exists but was never sent: the row goes back to
  `scheduled` (its slot is already due), so the next dispatch sends it after the usual rechecks.
  Recovery itself never sends. A crash is not counted as an attempt: the sender never failed;
- a Graph draft id is stored but Microsoft has neither the draft nor a sent copy: only after
  GRAPH_RECREATE_AFTER (decided inside the lookup, mail/graph_recovery.py) is the id cleared and
  the row reset (a fresh draft is made); sooner, or when Microsoft cannot be asked, the row is
  skipped and looked at again next run.
Each row is handled in its own short transaction, so no row lock is held during a Microsoft call
and one slow mailbox cannot block the others. Rows another worker holds are skipped, not waited
for. Running it twice changes nothing.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.core.clock import now
from app.core.clock_service import refresh_offset
from app.mail.senders import (
    RecoveryState,
    RecoveryVerdict,
    record_recovered_send,
    recovery_verdict,
)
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
        finished: Rows completed as `sent` because their email had already been handed over.
        skipped: Rows left `sending` because the answer was not safe to act on yet (Microsoft
            could not be asked, or the draft was not found too soon after the claim); they are
            looked at again on the next run.
    """

    reset: int = 0
    finished: int = 0
    skipped: int = 0


def _reset(message: OutreachMessage, *, clear_draft: bool) -> None:
    """Put a stuck row back to `scheduled` without counting an attempt.

    Args:
        message: The locked row.
        clear_draft: Also forget the stored Graph draft id, so the next send makes a new draft
            (only when Microsoft is known to hold nothing for it).
    """
    message.status = OutreachMessageStatus.SCHEDULED
    message.claimed_by = None
    message.claimed_at = None
    if clear_draft:
        message.graph_draft_id = None


def _apply_verdict(
    db: Session, message: OutreachMessage, verdict: RecoveryVerdict
) -> RecoveryResult:
    """Act on the verdict for a locked, re-checked row (no commit).

    Returns:
        The counts of this one row (all zero is never returned: every branch counts something).
    """
    state = verdict.state
    if state is RecoveryState.SENT:
        assert verdict.result is not None  # a SENT verdict always carries the send result
        campaign = db.get(Campaign, message.campaign_id)
        assert campaign is not None  # CASCADE parent of the queue row
        # The claim time is when this attempt started.
        assert message.claimed_at is not None  # a `sending` row always has it (table CHECK)
        record_recovered_send(db, message, verdict)
        finalize_sent(db, message, campaign, verdict.result.sent_at, message.claimed_at)
        return RecoveryResult(finished=1)
    if state in (RecoveryState.NO_DRAFT, RecoveryState.DRAFT):
        _reset(message, clear_draft=False)  # a found draft is kept: that same draft is sent next
        return RecoveryResult(reset=1)
    if state is RecoveryState.MISSING:
        _reset(message, clear_draft=True)  # Microsoft holds nothing, long enough to be sure
        return RecoveryResult(reset=1)
    return RecoveryResult(skipped=1)  # UNKNOWN: no safe answer yet, look again next run


def _recover_one(db: Session, message_id: uuid.UUID, claimed_at: datetime) -> RecoveryResult | None:
    """Recover one stuck row in its own transaction, or return None if it changed meanwhile.

    The answer is asked with no row lock held (the lookups only read). The row is then locked
    and applied only if it is still the same stuck claim holding the same draft id; otherwise a
    live worker or another run got there first and the answer is dropped.
    """
    message = db.get(OutreachMessage, message_id)
    if message is None:
        return None
    verdict = recovery_verdict(db, message)
    db.commit()  # end the read-only transaction (nothing to write yet); no lock is held below
    locked = db.scalars(
        select(OutreachMessage)
        .where(
            OutreachMessage.id == message_id,
            OutreachMessage.status == OutreachMessageStatus.SENDING,
            OutreachMessage.claimed_at == claimed_at,
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).one_or_none()
    # The draft id must still be the one that was asked about (None for "no draft"): a live worker
    # may have stored or replaced it since, and then the answer no longer describes this row.
    if locked is None or locked.graph_draft_id != verdict.draft_id:
        db.rollback()
        return None
    outcome = _apply_verdict(db, locked, verdict)
    db.commit()
    return outcome


def recover_stuck(db: Session) -> RecoveryResult:
    """Reset or finish every message stuck in `sending` past the timeout, one row at a time.

    Args:
        db: Open session; this function owns the transactions and commits.

    Returns:
        How many rows were reset, finished and skipped.
    """
    refresh_offset(db)
    cutoff = now() - STUCK_TIMEOUT
    stuck = db.execute(
        select(OutreachMessage.id, OutreachMessage.claimed_at)
        .where(
            OutreachMessage.status == OutreachMessageStatus.SENDING,
            OutreachMessage.claimed_at.is_not(None),
            OutreachMessage.claimed_at < cutoff,
        )
        .order_by(OutreachMessage.claimed_at)
    ).all()
    db.commit()  # the candidate list is read-only; end its transaction before any lookup
    reset = finished = skipped = 0
    for message_id, claimed_at in stuck:
        outcome = _recover_one(db, message_id, claimed_at)
        if outcome is not None:
            reset += outcome.reset
            finished += outcome.finished
            skipped += outcome.skipped
    if reset or finished or skipped:
        logger.info("recover_stuck: reset=%d finished=%d skipped=%d", reset, finished, skipped)
    return RecoveryResult(reset=reset, finished=finished, skipped=skipped)
