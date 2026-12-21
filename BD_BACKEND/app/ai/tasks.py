"""Procrastinate tasks of the ai module: generate_embedding (M4-A1).

Needed so approving a knowledge item embeds it in the worker, not in the request. The task is a
thin wrapper around ai.embeddings.embed_knowledge_item. The content module cannot import ai, so
approval queues this job by its task name (GENERATE_EMBEDDING_TASK_NAME), with a queueing lock
on the item so one job per item waits at a time. Failures retry with exponential backoff; on the
last attempt the item is marked failed (class name only) and stays out of retrieval.
"""

import logging
import uuid

from procrastinate import JobContext, RetryStrategy
from sqlalchemy.orm import sessionmaker

from app.ai.adapter import AiError, build_embedding_provider
from app.ai.embeddings import embed_knowledge_item, mark_embedding_failed
from app.config import get_settings
from app.db import get_engine
from app.worker import app

logger = logging.getLogger(__name__)

GENERATE_EMBEDDING_TASK_NAME = "ai.generate_embedding"

# Three tries in all, waiting about 5 s and then 25 s between them (exponential_wait ** n). The
# adapter has its own short retries inside each try for timeouts, 429 and 5xx.
EMBEDDING_MAX_ATTEMPTS = 3
EMBEDDING_RETRY_BASE_SECONDS = 5


@app.task(
    name=GENERATE_EMBEDDING_TASK_NAME,
    retry=RetryStrategy(
        max_attempts=EMBEDDING_MAX_ATTEMPTS, exponential_wait=EMBEDDING_RETRY_BASE_SECONDS
    ),
    pass_context=True,
)
def generate_embedding(context: JobContext, item_id: str) -> None:
    """Thin wrapper: embed one knowledge item; retry on AI errors, mark failed on the last try.

    Raises:
        AiError: on any attempt but the last, so Procrastinate retries with backoff.
    """
    settings = get_settings()
    # expire_on_commit=False: the service commits and then keeps using the loaded item.
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    final_attempt = context.job.attempts + 1 >= EMBEDDING_MAX_ATTEMPTS
    with factory() as session:
        try:
            outcome = embed_knowledge_item(
                session,
                uuid.UUID(item_id),
                provider=build_embedding_provider(settings),
                settings=settings,
            )
        except AiError as error:
            session.rollback()
            if not final_attempt:
                raise
            # The last try also ends the job normally (no re-raise) so it is not retried again.
            mark_embedding_failed(session, uuid.UUID(item_id), error)
            return
    logger.info("generate_embedding finished item_id=%s outcome=%s", item_id, outcome)
