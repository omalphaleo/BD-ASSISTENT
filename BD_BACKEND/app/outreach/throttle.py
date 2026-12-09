"""The send gap: a mandatory 30 second pause between two sends of one mailbox.

Needed so a rep watching the execution monitor has a live safety window: the batch trickles out
one email at a time, and a defect (wrong text, wrong recipient) can be caught and the campaign
paused before the rest goes. The scheduler asks `next_gap_slot` for every message it is about to
schedule, so the gap is decided in one place and the sender needs no timers of its own.
"""

import random
import uuid
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.outreach.limits import COUNTED_STATUSES
from app.outreach.models import OutreachMessage

SEND_GAP_MIN_SECONDS: Final = 30
SEND_GAP_MAX_SECONDS: Final = 30
# The fixed spacing of the *estimated* slots (planned_for) of a batch: one send gap per email, in
# queue order, so the preview matches what next_gap_slot hands out. Planning uses the maximum (not
# a random pick) so a plan is reproducible and a test can assert exact times.
SEND_INTERVAL: Final = timedelta(seconds=SEND_GAP_MAX_SECONDS)
# Allowance for the Microsoft Graph round trip on top of the send gap (per email). With the gap it
# is the time one email occupies its mailbox: start-slot checks and follow-up planning
# (mailbox_busy.py) use it to size busy blocks.
GRAPH_SEND_OVERHEAD: Final = timedelta(seconds=10)
# The scheduler ticks once a minute, so it may hand out slots up to this far ahead. A message
# whose slot would fall later waits for the next tick instead of reserving a distant slot.
SLOT_HORIZON: Final = timedelta(seconds=60)


def pick_gap(rng: random.Random | None = None) -> timedelta:
    """A gap between the minimum and maximum (inclusive) in whole seconds; both are 30 now."""
    chooser = rng or random
    return timedelta(seconds=chooser.randint(SEND_GAP_MIN_SECONDS, SEND_GAP_MAX_SECONDS))


def next_gap_slot(
    db: Session,
    mailbox_id: uuid.UUID,
    current: datetime,
    *,
    rng: random.Random | None = None,
) -> datetime | None:
    """The earliest send time for a new message of this mailbox that keeps the gap.

    Args:
        db: Open session (read only here).
        mailbox_id: The mailbox that will send.
        current: The scheduler's clock reading (never read here, so tests control it).
        rng: Random source, injectable so tests are deterministic.

    Returns:
        `current` when the mailbox has been idle for a whole gap, otherwise the last counted
        send time plus a gap. None when that slot lies beyond `SLOT_HORIZON`: the message is
        left as it is and judged again on the next tick.
    """
    send_time = func.coalesce(OutreachMessage.sent_at, OutreachMessage.scheduled_for)
    # Only sends up to one horizon ahead matter. A follow-up already scheduled (or recorded)
    # days from now must not push every new email past the horizon, or nothing would ever be
    # scheduled again: the campaign would sit "running" while no email goes out.
    latest = db.scalar(
        select(func.max(send_time)).where(
            OutreachMessage.mailbox_id == mailbox_id,
            OutreachMessage.status.in_(COUNTED_STATUSES),
            send_time <= current + SLOT_HORIZON,
        )
    )
    if latest is None:
        return current
    slot = max(current, latest + pick_gap(rng))
    if slot - current > SLOT_HORIZON:
        return None
    return slot
