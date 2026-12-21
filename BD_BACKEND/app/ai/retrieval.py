"""Knowledge retrieval: pick the approved items that really fit a lead, or none (D-088, T-618).

Needed because drafting may only use approved knowledge, and an item that does not fit the lead
must never be offered to the model. Candidates are approved items with a vector made from their
current text and the configured model, whose size and industry tags match the lead. Every
candidate is scored by cosine similarity to the lead's query text; only items at or above the
configured threshold are kept. Case studies play the PROOF role (best two) and solutions the
OFFERING role (best one), at most three in all. If nothing passes, or the query embedding is
unavailable, NOTHING is supplied (fail closed) and the draft is written without knowledge; it is
never blocked and never falls back to "the newest items".
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import Select, Text, and_, any_, func, literal, or_, select
from sqlalchemy.orm import Session

from app.ai.adapter import AiError, EmbeddingProvider, EmbeddingTask, embed_text
from app.ai.contracts import MAX_KNOWLEDGE_ITEMS
from app.config import Settings
from app.content.knowledge import read_embedding_model
from app.content.models import (
    EMBEDDING_DIMENSION,
    IndustryProfileKey,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
    KnowledgeItemType,
    SizeProfileKey,
)

logger = logging.getLogger(__name__)

RETRIEVAL_TASK_NAME = "embed_retrieval_query"

# Short, text-free reasons logged when nothing is supplied (never the lead's or an item's text).
REASON_NO_CANDIDATES = "no_candidates"
REASON_NONE_PASSED = "none_above_threshold"
REASON_EMBEDDING_FAILED = "query_embedding_failed"


class KnowledgeRole(StrEnum):
    """What a supplied item may be used for: proof of results, or an offering to mention."""

    PROOF = "proof"
    OFFERING = "offering"


# Case studies are proof; solutions are offerings. No other type is ever supplied.
ROLE_BY_TYPE: dict[KnowledgeItemType, KnowledgeRole] = {
    KnowledgeItemType.CASE_STUDY: KnowledgeRole.PROOF,
    KnowledgeItemType.SOLUTION: KnowledgeRole.OFFERING,
}


def knowledge_role(item: KnowledgeItem) -> KnowledgeRole:
    """The role an item plays in a draft, from its type."""
    return ROLE_BY_TYPE[item.type]


@dataclass(frozen=True, slots=True)
class ScoredItem:
    """One candidate with its role and cosine similarity to the lead (1.0 = identical)."""

    item: KnowledgeItem
    role: KnowledgeRole
    similarity: float


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    """What retrieval supplies: the chosen items (best first) and, when empty, why.

    `reason` is a short code from the REASON_* constants, or None when something was supplied.
    """

    items: tuple[ScoredItem, ...]
    reason: str | None = None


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


def embed_lead_query(
    db: Session,
    query: RetrievalQuery,
    *,
    provider: EmbeddingProvider,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> list[float]:
    """Embed the lead's query text with the configured model.

    Raises:
        AiError: the embedding model is unavailable or the call failed.
    """
    return embed_text(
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


def score_candidates(db: Session, query: RetrievalQuery, vector: list[float]) -> list[ScoredItem]:
    """Every candidate of the allowed types with its similarity to `vector`, best first.

    No threshold is applied here, so the probe tool can show the items that were left out.
    Similarity is 1 minus pgvector's cosine distance (the vectors are normalised).
    """
    similarity = (1 - KnowledgeEmbedding.embedding.cosine_distance(vector)).label("similarity")
    statement = (
        _candidates(db, query)
        .where(KnowledgeItem.type.in_(list(ROLE_BY_TYPE)))
        .add_columns(similarity)
        .order_by(None)
        .order_by(similarity.desc(), KnowledgeItem.id)
    )
    return [
        ScoredItem(item, ROLE_BY_TYPE[item.type], float(score))
        for item, score in db.execute(statement).all()
    ]


def select_supplied(scored: list[ScoredItem], settings: Settings) -> tuple[ScoredItem, ...]:
    """Apply the threshold and the per-role and total caps to scored candidates.

    Keeps items at or above `knowledge_min_similarity`, then the best `knowledge_max_proof_items`
    proof items and the best `knowledge_max_offering_items` offering items, proof first, never
    more than MAX_KNOWLEDGE_ITEMS in total.
    """
    passing = [entry for entry in scored if entry.similarity >= settings.knowledge_min_similarity]
    passing.sort(key=lambda entry: (-entry.similarity, str(entry.item.id)))
    limits = {
        KnowledgeRole.PROOF: settings.knowledge_max_proof_items,
        KnowledgeRole.OFFERING: settings.knowledge_max_offering_items,
    }
    chosen = [
        entry
        for role in (KnowledgeRole.PROOF, KnowledgeRole.OFFERING)
        for entry in [e for e in passing if e.role is role][: limits[role]]
    ]
    return tuple(chosen[:MAX_KNOWLEDGE_ITEMS])


def retrieve_knowledge(
    db: Session,
    query: RetrievalQuery,
    *,
    provider: EmbeddingProvider,
    settings: Settings,
    sleep: Callable[[float], None] = time.sleep,
) -> RetrievalResult:
    """Choose the knowledge items to supply for one lead; fail closed on any trouble.

    Args:
        db: session (read only).
        query: the lead's size band, industry and ranking text.
        provider: embedding provider for the query text.
        settings: threshold, per-role counts, timeout and retries.
        sleep: waiting function for retries; tests pass a no-op.

    Returns:
        The chosen items best first, or an empty result with a short reason. A failed query
        embedding never raises and never falls back to other items (T-618 decision 4).
    """
    pool = _candidates(db, query).where(KnowledgeItem.type.in_(list(ROLE_BY_TYPE)))
    if db.scalar(select(func.count()).select_from(pool.order_by(None).subquery())) == 0:
        return RetrievalResult((), REASON_NO_CANDIDATES)
    try:
        vector = embed_lead_query(db, query, provider=provider, settings=settings, sleep=sleep)
    except AiError as error:
        logger.warning("retrieval_failed_closed error_class=%s", type(error).__name__)
        return RetrievalResult((), REASON_EMBEDDING_FAILED)
    chosen = select_supplied(score_candidates(db, query, vector), settings)
    return RetrievalResult(chosen, None if chosen else REASON_NONE_PASSED)
