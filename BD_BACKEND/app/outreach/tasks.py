"""Procrastinate tasks of the outreach module: scheduler tick, sending and recovery (M5-A5, A7).

Needed so the worker runs the whole sending flow without a person pressing anything. Three thin
wrappers over idempotent services:
- `outreach.scheduler_tick` (periodic, every minute): runs `scheduler.scheduler_tick`, then queues
  one `outreach.send_message` job for every due `scheduled` row (M5-A7 decision 7). A lost job is
  queued again by the next minute's tick, so the flow heals itself.
- `outreach.send_message` (async since M7-A4, so it can queue the owner's "reconnect needed" alert
  by name when Microsoft refused the mailbox): sends one row with `sending.send_message`. The
  queueing lock on the message id allows one waiting job per row; the row-level claim in the
  service is what really stops two workers sending the same email.
- `outreach.recover_stuck` (periodic, every 5 minutes): `recovery.recover_stuck`.
app.worker already lists this module in import_paths. Only one tick may wait in the queue
(queueing lock), and the service itself refuses to run two ticks at once (advisory lock).
"""

import asyncio
import logging
import math
import os
import uuid
from typing import Final

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so without the whole registry a foreign key cannot find
# its table and mapper setup raises NoReferencedTableError (same reason as campaigns.tasks).
# Must stay before `from app.worker import app`, which rebinds `app`.
import app.models  # noqa: F401
from app.core.clock import now
from app.core.clock_service import refresh_offset
from app.db import get_engine
from app.mail.connection_contracts import NOTIFY_MAILBOX_EVENT_TASK_NAME, MailboxEvent
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.recovery import recover_stuck
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import SendRunResult, send_message
from app.outreach.throttle import SLOT_HORIZON
from app.worker import app

logger = logging.getLogger(__name__)

SCHEDULER_TICK_TASK_NAME = "outreach.scheduler_tick"  # periodic, every minute (M5-A5)
SEND_MESSAGE_TASK_NAME = "outreach.send_message"  # one job per due message (M5-A7)
RECOVER_STUCK_TASK_NAME = "outreach.recover_stuck"  # periodic, resets stuck "sending" (M5-A7)

# Cron of the tick: every minute (m5.md section 8). Recovery is not urgent: a stuck row only
# waits for its 15-minute timeout, so every 5 minutes is enough.
SCHEDULER_TICK_CRON = "* * * * *"
RECOVER_STUCK_CRON = "*/5 * * * *"
# Bounds the jobs queued per tick; the caps let far fewer through, and the rest wait one minute.
MAX_SEND_JOBS_PER_TICK: Final = 500


def send_queueing_lock(message_id: uuid.UUID) -> str:
    """The queueing lock that allows one waiting send job per queue row."""
    return f"outreach_message:{message_id}"


def _session_factory() -> sessionmaker:
    """A session factory for one task run (expire_on_commit=False: services commit then read)."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def _run_tick() -> None:
    """One scheduler pass in its own session (counts are logged, never lead data)."""
    with _session_factory()() as session:
        scheduler_tick(session)


def _due_messages() -> list[tuple[uuid.UUID, float]]:
    """`scheduled` rows whose slot is due or within the look-ahead, with the seconds to wait.

    The scheduler hands out slots up to `SLOT_HORIZON` ahead (the 25-30 s send gap), so a send job
    is queued for each of them now and told to start at its slot, which keeps the gap exact
    instead of sending a whole minute's batch at the next tick.
    """
    with _session_factory()() as session:
        # This helper is also exercised independently of the scheduler task (and may be called
        # by a worker after a long-lived process has been idle).  Keep its clock in sync with the
        # persisted admin test clock just as the service wrappers do.
        refresh_offset(session)
        current = now()
        rows = session.execute(
            select(OutreachMessage.id, OutreachMessage.scheduled_for)
            .where(
                OutreachMessage.status == OutreachMessageStatus.SCHEDULED,
                OutreachMessage.scheduled_for <= current + SLOT_HORIZON,
            )
            .order_by(OutreachMessage.scheduled_for, OutreachMessage.id)
            .limit(MAX_SEND_JOBS_PER_TICK)
        )
        return [
            (message_id, max(0.0, (slot - current).total_seconds())) for message_id, slot in rows
        ]


async def defer_due_sends() -> int:
    """Queue one send job per due `scheduled` row, skipping rows that already have a waiting job.

    Returns:
        How many jobs were queued.
    """
    queued = 0
    for message_id, wait_seconds in await asyncio.to_thread(_due_messages):
        # A future slot becomes a delayed job; the sender's claim still refuses a row that was
        # paused (held) in the meantime, so a pause during the wait stops the send.
        options: dict[str, object] = {"queueing_lock": send_queueing_lock(message_id)}
        if wait_seconds > 0:
            options["schedule_in"] = {"seconds": math.ceil(wait_seconds)}
        try:
            await send_message_task.configure(**options).defer_async(message_id=str(message_id))
        except AlreadyEnqueued:
            continue
        queued += 1
    return queued


@app.periodic(cron=SCHEDULER_TICK_CRON)
@app.task(name=SCHEDULER_TICK_TASK_NAME, queueing_lock=SCHEDULER_TICK_TASK_NAME)
async def scheduler_tick_task(timestamp: int) -> None:
    """Run one scheduler pass, then queue the sends that are due.

    Async so the jobs are queued on the worker's own connection; the blocking database work runs
    in a thread.

    Args:
        timestamp: The scheduled run time that Procrastinate passes to every periodic task.
    """
    await asyncio.to_thread(_run_tick)
    queued = await defer_due_sends()
    if queued:
        logger.info("scheduler tick: queued %d send jobs", queued)


def _send_one(message_id: str) -> SendRunResult:
    """Blocking part of the send job: one session, one `send_message` call."""
    worker_id = f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    with _session_factory()() as session:
        return send_message(session, uuid.UUID(message_id), worker_id)


def reconnect_alert_lock(mailbox_id: uuid.UUID) -> str:
    """Queueing lock that allows one waiting "reconnect needed" alert per mailbox (M7-A4)."""
    return f"mailbox_event:{mailbox_id}:{MailboxEvent.NEEDS_RECONNECT}"


async def queue_reconnect_alert(mailbox_id: uuid.UUID) -> None:
    """Queue the owner's "reconnect needed" alert by task name (the B4 task registers it).

    By name because `outreach` may not import `notifications`. Ids only: the alert task looks the
    owner up itself, so no address or token travels in the job. One waiting job per mailbox, so a
    run of failed rows does not alert twice. Until M7-B4 registers the task the job is queued but
    cannot run; that is harmless and clears once B4 lands.
    """
    try:
        await app.configure_task(
            name=NOTIFY_MAILBOX_EVENT_TASK_NAME, queueing_lock=reconnect_alert_lock(mailbox_id)
        ).defer_async(mailbox_id=str(mailbox_id), event=str(MailboxEvent.NEEDS_RECONNECT))
    except AlreadyEnqueued:
        pass


@app.task(name=SEND_MESSAGE_TASK_NAME)
async def send_message_task(message_id: str) -> None:
    """Send one queue row (the service claims, rechecks, delivers and commits).

    Async so the owner's alert can be queued on the worker's own connection when Microsoft
    refused the mailbox (M7-A4); the blocking database work runs in a thread.

    Args:
        message_id: The `outreach_messages` id, as text.
    """
    run = await asyncio.to_thread(_send_one, message_id)
    if run.reconnect_mailbox_id is not None:
        await queue_reconnect_alert(run.reconnect_mailbox_id)


@app.periodic(cron=RECOVER_STUCK_CRON)
@app.task(name=RECOVER_STUCK_TASK_NAME, queueing_lock=RECOVER_STUCK_TASK_NAME)
def recover_stuck_task(timestamp: int) -> None:
    """Reset or finish messages stuck in `sending` past the timeout.

    Args:
        timestamp: The scheduled run time that Procrastinate passes to every periodic task.
    """
    with _session_factory()() as session:
        recover_stuck(session)
