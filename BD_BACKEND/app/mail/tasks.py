"""Procrastinate tasks of the mail module: the mailbox poll and reply triage (M6-A6).

Needed so the reply pipeline runs on its own. Two thin wrappers over services in mail/poller.py:
- `mail.poll_mailboxes` (periodic, every 3 minutes): polls each active mailbox in turn under that
  mailbox's lock (mail/locks.py), then queues one `mail.triage_inbound` job for every stored reply
  that still waits, which also catches replies a crash left behind (the sweep, M6-A6 decision 2).
  One mailbox failing is logged and never stops the others (decision 5).
- `mail.triage_inbound`: triages one stored reply and applies its effects, then queues
  `notifications.notify_reply` by name (mail never imports notifications) whenever the reply has a
  category (decision 6). It has no Procrastinate retry: the next poll's sweep queues it again, and
  only for replies stored in the last 7 days (decision 8).
app.worker already lists this module in import_paths. Blocking database work runs in a thread so
the jobs are queued on the worker's own connection, like outreach/tasks.py.
"""

import asyncio
import logging
import os
import uuid
from typing import Final

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

# The worker never imports every model, so the whole registry must load before mapper setup
# (same reason as outreach.tasks). Must stay before `from app.worker import app`.
import app.models  # noqa: F401
from app.config import get_settings
from app.core.clock_service import refresh_offset
from app.db import get_engine
from app.mail.locks import acquire_mailbox_lock, release_mailbox_lock
from app.mail.poller import PollResult, poll_mailbox, triage_stored_reply
from app.mail.reply_contracts import NOTIFY_REPLY_TASK_NAME, ReplyOutcome
from app.mail.source import get_mail_source
from app.mail.triage import build_triage_provider
from app.outreach.models import Mailbox
from app.worker import app

logger = logging.getLogger(__name__)

POLL_MAILBOXES_TASK_NAME: Final = "mail.poll_mailboxes"  # periodic, every 3 minutes (plan §8)
TRIAGE_INBOUND_TASK_NAME: Final = "mail.triage_inbound"  # one job per stored inbound message

POLL_MAILBOXES_CRON: Final = "*/3 * * * *"


def triage_queueing_lock(inbound_message_id: uuid.UUID) -> str:
    """The queueing lock that allows one waiting triage job per stored reply."""
    return f"triage_inbound:{inbound_message_id}"


def notify_queueing_lock(inbound_message_id: uuid.UUID) -> str:
    """The queueing lock of the notify job for one reply.

    Same value as `notifications.reply_tasks.notify_reply_queueing_lock`; it is repeated here
    because mail must not import notifications. A test keeps the two equal.
    """
    return f"notify_reply:{inbound_message_id}"


def _session_factory() -> sessionmaker:
    """A session factory for one task run (expire_on_commit=False: services commit then read)."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def _active_mailbox_ids() -> list[uuid.UUID]:
    """Ids of the mailboxes to poll: the active ones, in a stable order."""
    with _session_factory()() as session:
        return list(
            session.scalars(select(Mailbox.id).where(Mailbox.is_active).order_by(Mailbox.id))
        )


def _poll_one(mailbox_id: uuid.UUID) -> PollResult | None:
    """Poll one mailbox under its lock in its own session.

    Returns:
        The poll result, or None when the mailbox is gone or inactive, or another worker holds
        its lock (that worker's poll covers it).
    """
    worker_id = f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    with _session_factory()() as session:
        refresh_offset(session)  # keep the clock in step with the persisted admin test clock
        mailbox = session.get(Mailbox, mailbox_id)
        if mailbox is None or not mailbox.is_active:
            return None
        if not acquire_mailbox_lock(session, mailbox_id, worker_id):
            return None
        try:
            return poll_mailbox(session, mailbox, get_mail_source(session, mailbox))
        finally:
            # A failed poll leaves the session in an aborted transaction; clear it so the
            # lock row can be deleted, otherwise it would wait for its 10-minute expiry.
            session.rollback()
            release_mailbox_lock(session, mailbox_id, worker_id)


async def _queue_triage(inbound_message_id: uuid.UUID) -> bool:
    """Queue one triage job for a stored reply; False when one is already waiting."""
    try:
        await triage_inbound_task.configure(
            queueing_lock=triage_queueing_lock(inbound_message_id)
        ).defer_async(inbound_message_id=str(inbound_message_id))
    except AlreadyEnqueued:
        return False
    return True


def queue_triage(inbound_message_id: uuid.UUID) -> bool:
    """Queue one triage job from synchronous code, such as the Simulate route (M6-A7).

    Uses the same task and queueing lock as the poller, so a simulated reply takes the path of a
    polled one. Opens the app's own connection because the API process does not hold it open.

    Returns:
        True if queued, False when a job for this reply is already waiting.
    """

    async def _defer() -> bool:
        async with app.open_async():
            return await _queue_triage(inbound_message_id)

    return asyncio.run(_defer())


async def _queue_notify(inbound_message_id: uuid.UUID) -> bool:
    """Queue the alert job of one reply; False when one is already waiting.

    By name: mail must not import notifications.
    """
    try:
        await app.configure_task(
            name=NOTIFY_REPLY_TASK_NAME,
            queueing_lock=notify_queueing_lock(inbound_message_id),
        ).defer_async(inbound_message_id=str(inbound_message_id))
    except AlreadyEnqueued:
        return False
    return True


def queue_notify(inbound_message_id: uuid.UUID) -> bool:
    """Queue the alert job from synchronous code (a manual result on the handled route).

    Returns:
        True if queued, False when a job for this reply is already waiting.
    """

    async def _defer() -> bool:
        async with app.open_async():
            return await _queue_notify(inbound_message_id)

    return asyncio.run(_defer())


@app.periodic(cron=POLL_MAILBOXES_CRON)
@app.task(name=POLL_MAILBOXES_TASK_NAME, queueing_lock=POLL_MAILBOXES_TASK_NAME)
async def poll_mailboxes_task(timestamp: int) -> None:
    """Poll every active mailbox, then queue triage for the replies that wait.

    Args:
        timestamp: The scheduled run time that Procrastinate passes to every periodic task.
    """
    for mailbox_id in await asyncio.to_thread(_active_mailbox_ids):
        try:
            result = await asyncio.to_thread(_poll_one, mailbox_id)
        except Exception as error:  # noqa: BLE001 - one bad mailbox must not stop the others
            # Mailbox id and error class only: never lead data or reply text in logs.
            logger.error("poll failed for mailbox %s: %s", mailbox_id, type(error).__name__)
            continue
        if result is None:
            continue
        queued = sum([await _queue_triage(reply_id) for reply_id in result.pending_triage])
        for reply_id in result.new_unsubscribes:
            try:
                await _queue_notify(reply_id)
            except Exception as error:  # noqa: BLE001 - the entry and opt-out are committed
                logger.error("alert not queued for reply %s: %s", reply_id, type(error).__name__)
        logger.info(
            "poll mailbox %s: %d stored, %d duplicate, %d unmatched, %d unsubscribe, "
            "%d triage jobs queued",
            mailbox_id,
            result.stored,
            result.duplicates,
            result.unmatched,
            result.unsubscribe_exceptions,
            queued,
        )


def _triage_one(inbound_message_id: uuid.UUID) -> ReplyOutcome | None:
    """Triage and apply one reply in its own session (the service commits)."""
    settings = get_settings()
    with _session_factory()() as session:
        refresh_offset(session)
        return triage_stored_reply(
            session,
            inbound_message_id,
            provider=build_triage_provider(settings),
            settings=settings,
        )


@app.task(name=TRIAGE_INBOUND_TASK_NAME)
async def triage_inbound_task(inbound_message_id: str) -> None:
    """Triage one stored reply, then queue its alert job.

    Args:
        inbound_message_id: The `inbound_messages` id, as text.

    Raises:
        Exception: Any failure of the triage itself is logged (id and class only) and re-raised
            so the job shows as failed; the next poll's sweep queues the reply again.
    """
    reply_id = uuid.UUID(inbound_message_id)
    try:
        outcome = await asyncio.to_thread(_triage_one, reply_id)
    except Exception as error:
        logger.error("triage failed for reply %s: %s", reply_id, type(error).__name__)
        raise
    # Bounces and the D-080 exception have no category, so they never alert (D-096).
    if outcome is None or outcome.inbound_message_id is None or outcome.category is None:
        return
    # If this fails the job retries safely.
    await _queue_notify(outcome.inbound_message_id)
