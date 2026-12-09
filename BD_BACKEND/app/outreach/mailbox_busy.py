"""What a mailbox is already busy with on a day: its queued emails and the busy blocks they form.

Needed so two campaigns never send from one mailbox at the same time: start-slot validation
(start_slots.py) and follow-up planning (planning.py, scheduler.py) must agree on when a mailbox
is occupied, so that rule lives here once. Emails within one email-slot of each other form one
continuous busy block; a new batch may only run in the gaps between blocks.

Rules:
- A queued email occupies `[send_at, send_at + per_email)`, where `per_email` is the send gap plus
  the Graph latency allowance (throttle.py). Emails whose spans touch or overlap merge into one
  block (D-083 pacing: two sends of one mailbox never overlap).
- Only emails still waiting (planned, deferred, scheduled) form blocks. Sent and sending ones
  still count toward the daily cap, so `load_mailbox_day` returns both numbers.
"""

import uuid
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.outreach.limits import COUNTED_STATUSES
from app.outreach.models import OutreachMessage, OutreachMessageStatus

# Messages that still occupy a send slot of their mailbox on a day (sent, sending or waiting).
LOAD_STATUSES: Final = (
    *COUNTED_STATUSES,
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.DEFERRED,
)
# The subset that has not gone out yet: it still needs send time.
WAITING_STATUSES: Final = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.DEFERRED,
    OutreachMessageStatus.SCHEDULED,
)

BusyBlock = tuple[datetime, datetime]


def load_mailbox_day(
    db: Session,
    mailbox_id: uuid.UUID,
    day_start: datetime,
    day_end: datetime,
    *,
    exclude_campaign_id: uuid.UUID | None = None,
    exclude_message_ids: Collection[uuid.UUID] = (),
) -> tuple[int, list[datetime]]:
    """(emails on the mailbox in [day_start, day_end), send times of those still waiting).

    A message's time is when it was sent, else scheduled, else planned. The count feeds the daily
    cap; the waiting times feed `busy_blocks`.

    Args:
        db: Open session (read only; pending changes of the session are flushed first by SQLAlchemy
            autoflush, so rows added in the same run are seen).
        mailbox_id: The mailbox.
        day_start: Inclusive UTC start of the local day.
        day_end: Exclusive UTC end of the local day.
        exclude_campaign_id: Leave out this campaign's own messages (it spaces itself).
        exclude_message_ids: Leave out these messages (rows about to be re-planned by the caller).
    """
    when = func.coalesce(
        OutreachMessage.sent_at, OutreachMessage.scheduled_for, OutreachMessage.planned_for
    )
    query = select(OutreachMessage.status, when).where(
        OutreachMessage.mailbox_id == mailbox_id,
        OutreachMessage.status.in_(LOAD_STATUSES),
        when >= day_start,
        when < day_end,
    )
    if exclude_campaign_id is not None:
        query = query.where(OutreachMessage.campaign_id != exclude_campaign_id)
    if exclude_message_ids:
        query = query.where(OutreachMessage.id.not_in(list(exclude_message_ids)))
    rows = db.execute(query).all()
    waiting_times = sorted(moment for status, moment in rows if status in WAITING_STATUSES)
    return len(rows), waiting_times


def busy_blocks(send_times: list[datetime], per_email: timedelta) -> list[BusyBlock]:
    """Merge email send times into contiguous busy blocks `[block_start, block_end)`.

    Each email occupies `per_email` from its time; an email starting no later than the end of the
    current block extends it, so a batch of 50 at the send pace is one block, not 50.

    Args:
        send_times: Send times of the waiting emails (any order).
        per_email: Send gap plus Graph overhead.
    """
    blocks: list[BusyBlock] = []
    for send_at in sorted(send_times):
        end_at = send_at + per_email
        if blocks and send_at <= blocks[-1][1]:
            blocks[-1] = (blocks[-1][0], max(blocks[-1][1], end_at))
        else:
            blocks.append((send_at, end_at))
    return blocks


def overlapping_block_end(
    blocks: list[BusyBlock], start_at: datetime, end_at: datetime
) -> datetime | None:
    """End of the first busy block that overlaps `[start_at, end_at)`, or None when it is free."""
    for block_start, block_end in blocks:
        if block_start < end_at and start_at < block_end:
            return block_end
    return None
