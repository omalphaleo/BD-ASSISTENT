"""Procrastinate task of the knowledge pipeline: process_knowledge_source (T-607, T-611).

Needed so a document or pasted text is analysed in the worker, not in the upload request. The
task is a thin wrapper around ai.knowledge_pipeline.process_source. The content module cannot
import ai, so adding a source queues this job by its task name (PROCESS_SOURCE_TASK_NAME in
content/knowledge_sources.py) with a queueing lock per source, so one job per source waits at a
time. A source that cannot be read fails at once with a readable message (retrying cannot help).
A model failure retries with exponential backoff; on the last attempt the source is marked failed
with fixed wording, never the provider's message or any document text. T-611: the same task
crawls a website source (it opens the safe fetcher only for one); any crash on the last attempt
leaves the source failed with a short fixed message, never stuck in a running status, and a retry
resumes safely because a page counts as analysed only once its candidates are written.
T-623: when the AI stays rate limited (or a run reaches its time slice) the source is paused,
not failed: it keeps the extracting status with a note, and the same job is scheduled again after
CONTINUE_DELAY_SECONDS, at most MAX_CONTINUATIONS times (T-668: when Groq asks for a long wait or
its daily limit is reached, the next run is scheduled for then and is not counted); after that
the source is failed with a message that points to Retry. Each continuation resumes from the
progress saved per batch.
T-666: a job cut off by a worker restart would stay "doing" for ever. `ai.resume_knowledge_jobs`
(at worker start and every 5 minutes) queues it again, see ai/knowledge_recovery.py.
"""

import asyncio
import logging
import math
import uuid
from pathlib import Path

import procrastinate
from procrastinate import JobContext, RetryStrategy
from sqlalchemy.orm import Session, sessionmaker

from app.ai.adapter import AiError, AiInvalidOutputError, build_provider
from app.ai.knowledge_pacing import HINT_MARGIN_SECONDS, MAX_WAIT_SECONDS, shared_pacer
from app.ai.knowledge_pipeline import (
    AI_BUSY_MESSAGE,
    AI_INVALID_MESSAGE,
    AI_UNAVAILABLE_MESSAGE,
    DAILY_LIMIT_NOTE,
    PAUSED_NOTE,
    UNEXPECTED_FAILURE_MESSAGE,
    SourceFailedError,
    SourcePausedError,
    mark_source_failed,
    mark_source_paused,
    process_source,
)
from app.ai.knowledge_recovery import resume_stalled_jobs
from app.config import get_settings
from app.content.knowledge_fetcher import SafeFetcher
from app.db import get_engine
from app.imports.storage import LocalDiskStorage
from app.worker import app

logger = logging.getLogger(__name__)

PROCESS_SOURCE_TASK_NAME = "ai.process_knowledge_source"
RESUME_JOBS_TASK_NAME = "ai.resume_knowledge_jobs"  # periodic (T-666)
RESUME_JOBS_CRON = "*/5 * * * *"
KNOWLEDGE_SUBFOLDER = "knowledge"

# Three tries in all, waiting about 10 s and then 100 s between them (exponential_wait ** n). The
# adapter has its own short retries inside each model call for timeouts, 429 and 5xx.
SOURCE_MAX_ATTEMPTS = 3
SOURCE_RETRY_BASE_SECONDS = 10
# T-623: a paused source is tried again after this long, at most this many times in a row.
CONTINUE_DELAY_SECONDS = 120
MAX_CONTINUATIONS = 30


def _schedule_continuation(
    source_id: uuid.UUID, continuation: int, restarts: int, delay_seconds: int
) -> None:
    """Queue this task again after `delay_seconds`, from inside the running worker.

    A copy of the app with its own connection is used, because the worker's own connection
    belongs to its event loop; the job lands in the same queue and the worker picks it up.
    """

    async def _defer() -> None:
        connector = procrastinate.PsycopgConnector(conninfo=get_settings().psycopg_conninfo)
        own = app.with_connector(connector)
        async with own.open_async():
            await own.configure_task(
                name=PROCESS_SOURCE_TASK_NAME,
                schedule_in={"seconds": delay_seconds},
                queueing_lock=f"knowledge_source:{source_id}",
            ).defer_async(
                source_id=str(source_id), continuation=continuation, restarts=restarts
            )

    asyncio.run(_defer())


def _pause(
    session: Session,
    source_id: uuid.UUID,
    paused: SourcePausedError,
    continuation: int,
    restarts: int,
) -> None:
    """Note why the source waits and schedule the next run, or fail it after too many tries.

    A long wait the AI service asked for, and its daily limit, do not count as a continuation
    (T-668): the next run is at the time the service allows, at least CONTINUE_DELAY_SECONDS away.
    """
    hint = paused.retry_after_seconds or 0
    long_wait = paused.daily_limit or hint > MAX_WAIT_SECONDS
    if not long_wait and continuation >= MAX_CONTINUATIONS:
        mark_source_failed(session, source_id, AI_BUSY_MESSAGE)
        return
    delay = max(CONTINUE_DELAY_SECONDS, math.ceil(hint + HINT_MARGIN_SECONDS))
    following = continuation if long_wait else continuation + 1
    mark_source_paused(session, source_id, DAILY_LIMIT_NOTE if paused.daily_limit else PAUSED_NOTE)
    _schedule_continuation(source_id, following, restarts, delay)
    logger.info(
        "knowledge ai wait seconds=%s reason=%s source_id=%s continuation=%s",
        delay,
        "daily_limit" if paused.daily_limit else "source_paused",
        source_id,
        following,
    )


@app.task(
    name=PROCESS_SOURCE_TASK_NAME,
    retry=RetryStrategy(
        max_attempts=SOURCE_MAX_ATTEMPTS, exponential_wait=SOURCE_RETRY_BASE_SECONDS
    ),
    pass_context=True,
)
def process_knowledge_source(
    context: JobContext, source_id: str, continuation: int = 0, restarts: int = 0
) -> None:
    """Thin wrapper: process one source; pause on a busy AI, retry other AI errors.

    `continuation` counts the automatic continuations so far (0 for a fresh or Retry run), and
    `restarts` how often a worker restart cut the source's job off (T-666).

    Raises:
        AiError: on any attempt but the last, so Procrastinate retries with backoff.
    """
    settings = get_settings()
    # expire_on_commit=False: the pipeline commits several times and keeps using loaded rows.
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    final_attempt = context.job.attempts + 1 >= SOURCE_MAX_ATTEMPTS
    identifier = uuid.UUID(source_id)
    with factory() as session:
        try:
            outcome = process_source(
                session,
                identifier,
                provider=build_provider(settings),
                settings=settings,
                storage=LocalDiskStorage(Path(settings.upload_dir) / KNOWLEDGE_SUBFOLDER),
                # Only a website source opens it: the one place that touches the network.
                fetcher_factory=lambda: SafeFetcher(settings),
                pacer=shared_pacer(settings),
            )
        except SourcePausedError as paused:
            session.rollback()
            _pause(session, identifier, paused, continuation, restarts)
            return
        except SourceFailedError as error:
            # Retrying cannot fix an unreadable source, so the job ends normally.
            session.rollback()
            mark_source_failed(session, identifier, error.message)
            return
        except AiError as error:
            session.rollback()
            if not final_attempt:
                raise
            message = (
                AI_INVALID_MESSAGE
                if isinstance(error, AiInvalidOutputError)
                else AI_UNAVAILABLE_MESSAGE
            )
            mark_source_failed(session, identifier, message)
            return
        except Exception:
            session.rollback()
            if not final_attempt:
                raise
            logger.exception("process_knowledge_source failed source_id=%s", source_id)
            mark_source_failed(session, identifier, UNEXPECTED_FAILURE_MESSAGE)
            return
    logger.info("process_knowledge_source finished source_id=%s outcome=%s", source_id, outcome)


def _sessions() -> Session:
    """A new session on the app's engine; the caller closes it."""
    return Session(get_engine(), expire_on_commit=False)


async def resume_on_startup(worker_app: procrastinate.App) -> None:
    """Start-up hook: queue again the knowledge jobs a restart cut off."""
    await resume_stalled_jobs(worker_app, _sessions)


app.add_startup_hook(resume_on_startup)


@app.periodic(cron=RESUME_JOBS_CRON)
@app.task(name=RESUME_JOBS_TASK_NAME, queueing_lock=RESUME_JOBS_TASK_NAME)
async def resume_knowledge_jobs_task(timestamp: int) -> None:
    """The same check while the worker runs.

    Args:
        timestamp: The scheduled run time that Procrastinate passes to every periodic task.
    """
    await resume_stalled_jobs(app, _sessions)
