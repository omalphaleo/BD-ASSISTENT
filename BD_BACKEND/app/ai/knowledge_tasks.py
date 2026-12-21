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
CONTINUE_DELAY_SECONDS, at most MAX_CONTINUATIONS times; after that the source is failed with a
message that points to Retry. Each continuation resumes from the progress saved per batch.
"""

import asyncio
import logging
import uuid
from pathlib import Path

import procrastinate

from procrastinate import JobContext, RetryStrategy
from sqlalchemy.orm import sessionmaker

from app.ai.adapter import AiError, AiInvalidOutputError, build_provider
from app.ai.knowledge_pacing import shared_pacer
from app.ai.knowledge_pipeline import (
    AI_BUSY_MESSAGE,
    AI_INVALID_MESSAGE,
    AI_UNAVAILABLE_MESSAGE,
    UNEXPECTED_FAILURE_MESSAGE,
    SourceFailedError,
    SourcePausedError,
    mark_source_failed,
    mark_source_paused,
    process_source,
)
from app.config import get_settings
from app.content.knowledge_fetcher import SafeFetcher
from app.db import get_engine
from app.imports.storage import LocalDiskStorage
from app.worker import app

logger = logging.getLogger(__name__)

PROCESS_SOURCE_TASK_NAME = "ai.process_knowledge_source"
KNOWLEDGE_SUBFOLDER = "knowledge"

# Three tries in all, waiting about 10 s and then 100 s between them (exponential_wait ** n). The
# adapter has its own short retries inside each model call for timeouts, 429 and 5xx.
SOURCE_MAX_ATTEMPTS = 3
SOURCE_RETRY_BASE_SECONDS = 10
# T-623: a paused source is tried again after this long, at most this many times in a row.
CONTINUE_DELAY_SECONDS = 120
MAX_CONTINUATIONS = 30


def _schedule_continuation(source_id: uuid.UUID, continuation: int) -> None:
    """Queue this task again after CONTINUE_DELAY_SECONDS, from inside the running worker.

    A copy of the app with its own connection is used, because the worker's own connection
    belongs to its event loop; the job lands in the same queue and the worker picks it up.
    """

    async def _defer() -> None:
        connector = procrastinate.PsycopgConnector(conninfo=get_settings().psycopg_conninfo)
        own = app.with_connector(connector)
        async with own.open_async():
            await own.configure_task(
                name=PROCESS_SOURCE_TASK_NAME,
                schedule_in={"seconds": CONTINUE_DELAY_SECONDS},
                queueing_lock=f"knowledge_source:{source_id}",
            ).defer_async(source_id=str(source_id), continuation=continuation)

    asyncio.run(_defer())


@app.task(
    name=PROCESS_SOURCE_TASK_NAME,
    retry=RetryStrategy(
        max_attempts=SOURCE_MAX_ATTEMPTS, exponential_wait=SOURCE_RETRY_BASE_SECONDS
    ),
    pass_context=True,
)
def process_knowledge_source(
    context: JobContext, source_id: str, continuation: int = 0
) -> None:
    """Thin wrapper: process one source; pause on a busy AI, retry other AI errors.

    `continuation` counts the automatic continuations so far (0 for a fresh or Retry run).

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
        except SourcePausedError:
            session.rollback()
            if continuation >= MAX_CONTINUATIONS:
                mark_source_failed(session, identifier, AI_BUSY_MESSAGE)
                return
            mark_source_paused(session, identifier)
            _schedule_continuation(identifier, continuation + 1)
            logger.info(
                "knowledge source paused source_id=%s continuation=%s", source_id, continuation + 1
            )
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
