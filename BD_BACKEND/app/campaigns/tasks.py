"""Procrastinate task of the campaigns module: draft_sequence, one job per lead (M4-B3).

Needed so drafting runs in the worker, not in the request that submits a campaign. The task is a
thin wrapper around campaigns.drafting.run_draft; app.worker already lists this module in
import_paths. One job may wait in the queue per sequence (queueing lock on the sequence id), the
service skips a finished sequence, and a provider outage is retried with growing waits.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Iterable

import procrastinate
from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy.orm import sessionmaker

# The worker never imports app.outreach.models, so without the whole registry the
# campaigns.mailbox_id foreign key cannot find 'mailboxes' and mapper setup raises
# NoReferencedTableError. Must stay before `from app.worker import app`, which rebinds `app`.
import app.models  # noqa: F401
from app.ai.adapter import AiUnavailableError
from app.campaigns.drafting import run_draft
from app.campaigns.wiring import get_drafting_engine
from app.core.ai_email_logger import log_draft_job
from app.db import get_engine
from app.worker import app

logger = logging.getLogger(__name__)

DRAFT_SEQUENCE_TASK_NAME = "campaigns.draft_sequence"

# Retries only for "the provider is down" (timeout, 429, 5xx after the adapter's own retries):
# five tries with waits of about 1, 2, 4 and 8 minutes. Anything else fails at once, because
# trying again cannot fix it. After the last try the sequence stays "generating" and the owner
# can re-queue it (POST /campaigns/{id}/retry).
DRAFT_RETRY = procrastinate.RetryStrategy(
    max_attempts=5, exponential_wait=60, retry_exceptions={AiUnavailableError}
)


def queueing_lock_for(sequence_id: uuid.UUID) -> str:
    """The queueing lock that allows one waiting draft job per sequence."""
    return f"sequence:{sequence_id}"


@app.task(name=DRAFT_SEQUENCE_TASK_NAME, retry=DRAFT_RETRY)
def draft_sequence(sequence_id: str, feedback: str | None = None) -> None:
    """Thin wrapper: open a session, draft one sequence and record how long the job took."""
    # expire_on_commit=False: run_draft commits once and still reads the sequence afterwards.
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    logger.info("draft_job_started sequence_id=%s has_feedback=%s", sequence_id, bool(feedback))
    started = time.perf_counter()
    outcome = "failed"
    try:
        with factory() as session:
            status = run_draft(session, uuid.UUID(sequence_id), get_drafting_engine(), feedback)
        outcome = status.value if status else "skipped"
    finally:
        # In `finally` so a job that raises (provider down, rate limit) is timed too.
        log_draft_job(
            sequence_id=sequence_id, seconds=time.perf_counter() - started, outcome=outcome
        )
    # None means run_draft found nothing to do (already drafted, or no longer generating).
    logger.info(
        "draft_job_finished sequence_id=%s status=%s", sequence_id, status.value if status else None
    )


async def defer_draft_sequences(
    sequence_ids: Iterable[uuid.UUID], feedback: str | None = None
) -> int:
    """Queue one job per sequence, skipping any that already has a waiting job.

    Args:
        sequence_ids: The sequences to draft.
        feedback: The rep's guidance for a regenerate (M4-B4); None for a normal draft.

    Returns:
        How many jobs were queued.
    """
    ids = list(sequence_ids)
    queued = 0
    async with app.open_async():
        for sequence_id in ids:
            try:
                await draft_sequence.configure(
                    queueing_lock=queueing_lock_for(sequence_id)
                ).defer_async(sequence_id=str(sequence_id), feedback=feedback)
            except AlreadyEnqueued:
                # A job waiting in the queue, including one sleeping between retries, holds the
                # lock, so this request is dropped along with any new feedback. Log it so a
                # manual retry that sent nothing can be explained.
                logger.warning("draft_job_skipped_already_queued sequence_id=%s", sequence_id)
                continue
            queued += 1
    logger.info("draft_jobs_queued queued=%d skipped=%d", queued, len(ids) - queued)
    return queued


def queue_draft_sequences(sequence_ids: Iterable[uuid.UUID], feedback: str | None = None) -> int:
    """Queue the jobs from synchronous code (a route handler running in a worker thread)."""
    return asyncio.run(defer_draft_sequences(list(sequence_ids), feedback))
