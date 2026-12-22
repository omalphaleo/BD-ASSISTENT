"""Embedding service: turn an approved knowledge item into a stored vector (M4-A1, D-088).

Needed because an item is retrievable only when it is approved AND embedded, so something has
to call the embedding model and store the result with the model name, size and text hash that
made it. The generate_embedding task in ai/tasks.py is a thin wrapper around embed_knowledge_item,
which is idempotent: running it twice for the same text and model changes nothing. A failure is
recorded on the item (class name only) so admins can see it, and the item stays out of retrieval.
"""

import enum
import logging
import time
import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.adapter import AiError, EmbeddingProvider, EmbeddingTask, embed_text
from app.config import Settings
from app.content.knowledge import embedding_input, read_embedding_model
from app.content.models import (
    EMBEDDING_DIMENSION,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
)
from app.core.clock import now

logger = logging.getLogger(__name__)

EMBEDDING_TASK_NAME = "embed_knowledge_item"


class EmbeddingOutcome(enum.StrEnum):
    """What one run of the service did."""

    EMBEDDED = "embedded"  # a new vector was stored
    ALREADY_CURRENT = "already_current"  # a vector for this text and model already exists
    SKIPPED = "skipped"  # the item is gone or no longer approved, so nothing was stored


def embed_knowledge_item(
    db: Session,
    item_id: uuid.UUID,
    *,
    provider: EmbeddingProvider,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> EmbeddingOutcome:
    """Embed one approved item and store the vector (idempotent).

    The item is re-read after the provider call: if an admin edited or retired it meanwhile, the
    vector is thrown away rather than stored for text that is no longer approved.

    Args:
        db: session; this function commits.
        item_id: the knowledge item to embed.
        provider: the embedding provider (local fastembed, or the fake in tests).
        settings: supplies the timeout and the retry count.
        sleep: waiting function for retries; tests pass a no-op.

    Raises:
        AiUnavailableError: the provider kept failing or rejected the request.
        AiInvalidOutputError: the provider answered with a vector of the wrong size.
    """
    item = db.get(KnowledgeItem, item_id)
    if item is None or item.status is not KnowledgeItemStatus.APPROVED:
        return EmbeddingOutcome.SKIPPED
    model = read_embedding_model(db)
    existing = db.execute(
        select(KnowledgeEmbedding).where(KnowledgeEmbedding.knowledge_item_id == item.id)
    ).scalar_one_or_none()
    if (
        existing is not None
        and existing.content_hash == item.content_hash
        and existing.model_name == model
    ):
        return EmbeddingOutcome.ALREADY_CURRENT

    text_hash = item.content_hash
    vector = embed_text(
        provider=provider,
        task=EMBEDDING_TASK_NAME,
        model=model,
        text=embedding_input(item),
        embedding_task=EmbeddingTask.DOCUMENT,
        dimension=EMBEDDING_DIMENSION,
        timeout_seconds=settings.ai_timeout_seconds,
        max_retries=settings.ai_max_retries,
        sleep=sleep,
    )

    # Another session may have edited or retired the item during the (slow) provider call.
    db.refresh(item)
    if item.status is not KnowledgeItemStatus.APPROVED or item.content_hash != text_hash:
        return EmbeddingOutcome.SKIPPED
    if existing is not None:
        db.refresh(existing)
        existing.embedding = vector
        existing.model_name = model
        existing.dimension = EMBEDDING_DIMENSION
        existing.content_hash = text_hash
    else:
        db.add(
            KnowledgeEmbedding(
                knowledge_item_id=item.id,
                embedding=vector,
                model_name=model,
                dimension=EMBEDDING_DIMENSION,
                content_hash=text_hash,
            )
        )
    item.embedding_failed_at = None
    item.embedding_error_class = None
    db.commit()
    return EmbeddingOutcome.EMBEDDED


def mark_embedding_failed(db: Session, item_id: uuid.UUID, error: AiError) -> None:
    """Record on the item that the embedding job gave up, keeping only the error class name.

    Nothing is written if the item is gone or no longer approved: a draft or retired item has
    no embedding story to tell.
    """
    item = db.get(KnowledgeItem, item_id)
    if item is None or item.status is not KnowledgeItemStatus.APPROVED:
        return
    item.embedding_failed_at = now()
    item.embedding_error_class = type(error).__name__
    db.commit()
    logger.warning("embedding failed item_id=%s error_class=%s", item_id, type(error).__name__)
