"""Tests for re-queueing embeddings and the stale-model re-embed path (T-605).

Needed because the default embedding model changed from gemini-embedding-001 to the local bge
model: approved items embedded under the old name, items whose embedding job gave up and items
never embedded must all be re-queued (once, through the same queueing lock), while drafts,
retired items and items with a current vector must be left alone. Also proves the full path:
after the re-queued job runs, the item is retrievable again. Uses a fake queue and a fake model;
nothing here loads fastembed. Runs on real PostgreSQL with pgvector.
"""

import uuid
from collections.abc import Iterable

from factories.content import make_knowledge_embedding, make_knowledge_item
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import EmbeddingOutcome, embed_knowledge_item
from app.ai.local_embeddings import LocalEmbeddingProvider
from app.ai.retrieval import REASON_NO_CANDIDATES, KnowledgeRole, RetrievalQuery, retrieve_knowledge
from app.config import get_settings
from app.content.knowledge import DEFAULT_EMBEDDING_MODEL, requeue_embeddings
from app.content.models import (
    EMBEDDING_DIMENSION,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
)
from app.core.clock import now

OLD_MODEL = "gemini-embedding-001"


def _approved(db: Session, **overrides: object) -> KnowledgeItem:
    """An approved item (no vector unless the test adds one)."""
    return make_knowledge_item(
        db, status=KnowledgeItemStatus.APPROVED, approved_at=now(), **overrides
    )


def _failed(db: Session) -> KnowledgeItem:
    """An approved item whose embedding job gave up (failure marker set, no vector)."""
    return _approved(db, embedding_failed_at=now(), embedding_error_class="AiUnavailableError")


class _Queue:
    """Stands in for the Procrastinate queue: records item ids; ids in `waiting` are refused."""

    def __init__(self, waiting: set[uuid.UUID] | None = None) -> None:
        self.waiting = waiting or set()
        self.queued: list[uuid.UUID] = []

    def __call__(self, item_id: uuid.UUID) -> bool:
        if item_id in self.waiting:
            return False
        self.queued.append(item_id)
        return True


class _FakeBgeModel:
    """A fake fastembed model: a fixed non-unit vector, the same for documents and queries."""

    def embed(self, documents: Iterable[str], **_kwargs: object) -> list[list[float]]:
        """One vector per document."""
        return [[2.0] + [0.0] * (EMBEDDING_DIMENSION - 1) for _ in documents]

    def query_embed(self, query: Iterable[str], **_kwargs: object) -> list[list[float]]:
        """One vector per query."""
        return self.embed(query)


def test_requeues_missing_failed_old_model_and_stale_text(db_session: Session) -> None:
    """Never embedded, failed, old model name and changed text are queued; the rest are not."""
    never = _approved(db_session)
    failed = _failed(db_session)
    old_model = _approved(db_session)
    make_knowledge_embedding(db_session, item=old_model, model_name=OLD_MODEL)
    changed_text = _approved(db_session)
    make_knowledge_embedding(
        db_session, item=changed_text, model_name=DEFAULT_EMBEDDING_MODEL, content_hash="b" * 64
    )
    current = _approved(db_session)
    make_knowledge_embedding(db_session, item=current, model_name=DEFAULT_EMBEDDING_MODEL)
    draft = make_knowledge_item(db_session)
    retired = make_knowledge_item(db_session, status=KnowledgeItemStatus.RETIRED, retired_at=now())
    queue = _Queue()

    result = requeue_embeddings(db_session, queue)

    assert set(queue.queued) == {never.id, failed.id, old_model.id, changed_text.id}
    assert (result.needing_embedding, result.queued, result.already_waiting) == (4, 4, 0)
    assert current.id not in queue.queued
    assert draft.id not in queue.queued and retired.id not in queue.queued


def test_clears_the_failure_marker_and_counts_items_already_waiting(db_session: Session) -> None:
    """A failed item shows as pending again; an item with a job already waiting is not requeued."""
    failed = _failed(db_session)
    waiting = _approved(db_session)

    result = requeue_embeddings(db_session, _Queue(waiting={waiting.id}))

    db_session.refresh(failed)
    assert failed.embedding_failed_at is None and failed.embedding_error_class is None
    assert (result.needing_embedding, result.queued, result.already_waiting) == (2, 1, 1)


def test_nothing_to_do_queues_nothing(db_session: Session) -> None:
    """With only current vectors (or no items) the command queues nothing."""
    current = _approved(db_session)
    make_knowledge_embedding(db_session, item=current, model_name=DEFAULT_EMBEDDING_MODEL)
    queue = _Queue()

    result = requeue_embeddings(db_session, queue)

    assert queue.queued == [] and result.needing_embedding == 0


def test_an_old_model_item_is_re_embedded_and_becomes_retrievable(db_session: Session) -> None:
    """The job overwrites the old-named vector with the new model name, and retrieval finds it."""
    item = _approved(db_session)
    make_knowledge_embedding(db_session, item=item, model_name=OLD_MODEL)
    settings = get_settings()
    query = RetrievalQuery(size=None, industry=None, query_text="salesforce")
    provider = LocalEmbeddingProvider(
        model_name=DEFAULT_EMBEDDING_MODEL, loader=_FakeBgeModel  # type: ignore[arg-type]
    )
    before = retrieve_knowledge(db_session, query, provider=provider, settings=settings)
    # An old-model vector is not trusted: the item is not even a candidate yet.
    assert before.items == () and before.reason == REASON_NO_CANDIDATES

    outcome = embed_knowledge_item(
        db_session, item.id, provider=provider, settings=settings, sleep=lambda _s: None
    )

    assert outcome is EmbeddingOutcome.EMBEDDED
    rows = list(
        db_session.scalars(
            select(KnowledgeEmbedding).where(KnowledgeEmbedding.knowledge_item_id == item.id)
        )
    )
    assert [row.model_name for row in rows] == [DEFAULT_EMBEDDING_MODEL]
    found = retrieve_knowledge(db_session, query, provider=provider, settings=settings)
    # Now a candidate, and it passes the similarity threshold: the fake model gives the item and the
    # query the same direction (similarity 1.0), and a solution item is an offering candidate.
    assert [entry.item.id for entry in found.items] == [item.id]
    assert found.reason is None
    assert found.items[0].role is KnowledgeRole.OFFERING
    assert found.items[0].similarity >= settings.knowledge_min_similarity
