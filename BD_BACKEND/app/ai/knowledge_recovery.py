"""Queue again the knowledge jobs that a worker restart cut off (T-666).

Needed because Procrastinate never recovers a job by itself: when a worker is killed (for example
by a rebuild) its `ai.process_knowledge_source` job stays "doing" for ever and the source stays on
"Extracting". `ai.knowledge_tasks` calls resume_stalled_jobs() when the worker starts and every
5 minutes.

Only this one task is ever queued again. It is safe to repeat because the pipeline saves its
progress per batch; other jobs, above all email sending, could act twice and are left alone.
A job counts as cut off only when Procrastinate reports its worker as gone or silent for
STALLED_AFTER_SECONDS. A PostgreSQL advisory lock lets one worker at a time do this check, and
PostgreSQL releases it if that worker dies, so the lock can never get stuck.

The dead job is not retried in place: a new job is queued and the old one closed, so that the
restart count travels in the job arguments and the attempts used for AI errors are not consumed.
"""

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

import procrastinate
from procrastinate.exceptions import AlreadyEnqueued
from procrastinate.jobs import Job, Status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.knowledge_pipeline import mark_source_failed
from app.content.knowledge_sources import PROCESS_SOURCE_TASK_NAME, source_queueing_lock
from app.content.models import KnowledgeSource, KnowledgeSourceStatus

logger = logging.getLogger(__name__)

# A live worker updates its heartbeat every 10 seconds; five silent minutes means it is gone.
STALLED_AFTER_SECONDS: Final = 300
# How often one source may be queued again after a restart before it is failed.
MAX_RESTARTS: Final = 5
RESTART_LIMIT_MESSAGE: Final = (
    "Processing was stopped by repeated worker restarts. Use Retry to continue."
)
# Any constant works; it only has to be the same in every worker.
ADVISORY_LOCK_KEY: Final = 0x6B6E6F77  # "know"


@dataclass(frozen=True, slots=True)
class ResumeResult:
    """What one check did (counts only)."""

    resumed: int = 0
    failed: int = 0


def _fail_source(sessions: Callable[[], Session], source_id: uuid.UUID) -> None:
    """Mark an unfinished source failed, so the screen offers Retry; a ready one is left alone."""
    with sessions() as db:
        source = db.get(KnowledgeSource, source_id)
        if source is None or source.status is KnowledgeSourceStatus.READY:
            return
        source.note = None  # a progress note would read as if the work were still going on
        mark_source_failed(db, source_id, RESTART_LIMIT_MESSAGE)


async def _resume_one(
    app: procrastinate.App, sessions: Callable[[], Session], job: Job
) -> ResumeResult:
    """Queue a replacement for one cut-off job (or fail its source) and close the old job."""
    source_id = uuid.UUID(job.task_kwargs["source_id"])
    restarts = job.task_kwargs.get("restarts", 0)
    if restarts >= MAX_RESTARTS:
        await asyncio.to_thread(_fail_source, sessions, source_id)
        result = ResumeResult(failed=1)
    else:
        try:
            # Queued before the old job is closed: a crash in between loses nothing, and the
            # queueing lock stops the next check from queueing a second replacement.
            await app.configure_task(
                name=PROCESS_SOURCE_TASK_NAME, queueing_lock=source_queueing_lock(source_id)
            ).defer_async(
                source_id=str(source_id),
                continuation=job.task_kwargs.get("continuation", 0),
                restarts=restarts + 1,
            )
        except AlreadyEnqueued:
            pass  # a job for this source is already waiting and will do the work
        result = ResumeResult(resumed=1)
    await app.job_manager.finish_job(job, Status.FAILED, delete_job=False)
    logger.info(
        "knowledge job cut off job_id=%s source_id=%s restarts=%s failed=%s",
        job.id,
        source_id,
        restarts,
        result.failed,
    )
    return result


async def resume_stalled_jobs(
    app: procrastinate.App, sessions: Callable[[], Session]
) -> ResumeResult:
    """Find cut-off knowledge jobs and queue them again, at most MAX_RESTARTS times per source.

    Args:
        app: The app with an open connector (the running worker's).
        sessions: Makes a database session; one holds the lock for the whole check, others do the
            source updates (their commits must not release the lock).

    Returns:
        How many sources were queued again and how many were failed. Both are 0 when another
        worker is doing the check at this moment.
    """
    resumed = failed = 0
    with sessions() as lock_session:
        if not lock_session.scalar(select(func.pg_try_advisory_xact_lock(ADVISORY_LOCK_KEY))):
            return ResumeResult()
        jobs = await app.job_manager.get_stalled_jobs(
            task_name=PROCESS_SOURCE_TASK_NAME, seconds_since_heartbeat=STALLED_AFTER_SECONDS
        )
        for job in list(jobs):
            result = await _resume_one(app, sessions, job)
            resumed += result.resumed
            failed += result.failed
    return ResumeResult(resumed=resumed, failed=failed)
