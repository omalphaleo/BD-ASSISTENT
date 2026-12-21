"""One-off command: re-queue embeddings for approved knowledge items that lack a usable vector.

Needed after the embedding model changed (the old rows say `gemini-embedding-001`) or after the
embedding job gave up on items: nothing else re-queues them, because approval is the only other
trigger. Run `python -m app.content.reembed_all` in the api container; it only queues jobs, the
worker does the embedding. All the rules live in knowledge.requeue_embeddings, which uses the
same queue and per-item queueing lock as approval, so running it twice does not duplicate jobs.
It is an operator command, not an API action, so it writes no audit row (there is no acting
user); it logs counts only, never item text.
"""

import logging
import sys

from sqlalchemy.orm import sessionmaker

from app.content.knowledge import RequeueResult, queue_embedding, requeue_embeddings
from app.db import get_engine

logger = logging.getLogger(__name__)


def run() -> RequeueResult:
    """Re-queue every approved item without a usable vector and return the counts."""
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    with factory() as session:
        return requeue_embeddings(session, queue_embedding)


def main() -> None:
    """Command-line entry: run and print one summary line."""
    result = run()
    summary = (
        f"approved items needing an embedding: {result.needing_embedding}; "
        f"queued now: {result.queued}; job already waiting: {result.already_waiting}\n"
    )
    logger.info(
        "reembed_all finished needing=%s queued=%s", result.needing_embedding, result.queued
    )
    sys.stdout.write(summary)


if __name__ == "__main__":
    main()
