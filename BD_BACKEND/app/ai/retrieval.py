"""Knowledge retrieval: pick at most five approved, embedded items for a lead (M4-A1, D-088).

Needed because drafting may only use approved knowledge, and only items whose vector was made
from their current text and the configured model are safe to hand to the AI. Retrieval filters
by status, embedding freshness and the lead's size and industry, then ranks by pgvector cosine
distance ONLY when more than five candidates remain (M4-A1 decision 3). With five or fewer, all
are returned in a fixed order and no query embedding is made. If the query embedding fails while
ranking, the five most recently approved candidates are returned instead of failing the draft.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Select, Text, and_, any_, func, literal, or_, select
from sqlalchemy.orm import Session

from app.ai.adapter import AiError, AiProvider, EmbeddingTask, embed_text
from app.ai.contracts import MAX_KNOWLEDGE_ITEMS
from app.config import Settings
from app.content.knowledge import read_embedding_model
from app.content.models import (
    EMBEDDING_DIMENSION,
    IndustryProfileKey,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
    SizeProfileKey,
)

logger = logging.getLogger(__name__)

RETRIEVAL_TASK_NAME = "embed_retrieval_query"


@dataclass(frozen=True, slots=True)
class RetrievalQuery:
    """What retrieval needs about one lead: its size band, industry and a text to rank by.

    `query_text` is built by the caller from company-level facts only (industry, size band, job
    title, technologies); it must never hold a name, email address, phone number or LinkedIn URL.
    A size or industry of None means the lead's value is unknown: such a lead matches only items
    that carry no tag of that kind, so an item meant for enterprises is never shown to a lead
    whose size we cannot tell.
    """

    size: SizeProfileKey | None
    industry: IndustryProfileKey | None
    query_text: str


def _tag_matches(column: object, tag: str | None) -> object:
    """SQL condition: the item has no tags of this kind, or it carries the lead's tag."""
    untagged = func.cardinality(column) == 0
    if tag is None:
        return untagged
    # `tag = ANY(column)`: the column is a plain ARRAY in the model, which has no .contains().
    return or_(untagged, literal(tag, Text) == any_(column))  # type: ignore[arg-type]


def _candidates(db: Session, query: RetrievalQuery) -> Select[tuple[KnowledgeItem]]:
    """SELECT of every retrievable item for the lead, in the fixed order (newest approval first).

    Retrievable means: approved, with a vector made from the item's current text and the
    configured embedding model, and matching the lead's size and industry.
    """
    model = read_embedding_model(db)
    return (
        select(KnowledgeItem)
        .join(KnowledgeEmbedding, KnowledgeEmbedding.knowledge_item_id == KnowledgeItem.id)
        .where(
            and_(
                KnowledgeItem.status == KnowledgeItemStatus.APPROVED,
                KnowledgeEmbedding.content_hash == KnowledgeItem.content_hash,
                KnowledgeEmbedding.model_name == model,
                _tag_matches(KnowledgeItem.size_tags, query.size.value if query.size else None),
                _tag_matches(
                    KnowledgeItem.industry_tags, query.industry.value if query.industry else None
                ),
            )
        )
        .order_by(KnowledgeItem.approved_at.desc(), KnowledgeItem.id)
    )


def retrieve_knowledge(
    db: Session,
    query: RetrievalQuery,
    *,
    provider: AiProvider,
    settings: Settings,
    limit: int = MAX_KNOWLEDGE_ITEMS,
    sleep: Callable[[float], None] = time.sleep,
) -> list[KnowledgeItem]:
    """Return at most `limit` (default five) approved, embedded items for the lead.

    Args:
        db: session (read only).
        query: the lead's size band, industry and ranking text.
        provider: embedding provider, used only when more than `limit` candidates remain.
        settings: supplies the timeout and the retry count for the query embedding.
        limit: maximum number of items to return.
        sleep: waiting function for retries; tests pass a no-op.

    Returns:
        The items, best match first when ranked, newest approval first otherwise.
    """
    candidates = _candidates(db, query)
    count = db.scalar(select(func.count()).select_from(candidates.order_by(None).subquery()))
    if count is not None and count <= limit:
        return list(db.scalars(candidates))

    try:
        vector = embed_text(
            provider=provider,
            task=RETRIEVAL_TASK_NAME,
            model=read_embedding_model(db),
            text=query.query_text,
            embedding_task=EmbeddingTask.QUERY,
            dimension=EMBEDDING_DIMENSION,
            timeout_seconds=settings.ai_timeout_seconds,
            max_retries=settings.ai_max_retries,
            sleep=sleep,
        )
    except AiError as error:
        # Drafting must not fail because ranking is unavailable: use the fixed order instead.
        logger.warning("retrieval ranking skipped error_class=%s", type(error).__name__)
        return list(db.scalars(candidates.limit(limit)))

    ranked = candidates.order_by(None).order_by(
        KnowledgeEmbedding.embedding.cosine_distance(vector), KnowledgeItem.id
    )
    return list(db.scalars(ranked.limit(limit)))
