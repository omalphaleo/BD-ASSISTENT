"""Tests for knowledge retrieval on real PostgreSQL with pgvector (M4-A1, D-088).

Needed because drafting may only use approved knowledge: retrieval must return approved items
with a vector made from their current text and the configured model, match the lead's size and
industry, never return more than five, and rank by similarity only when more than five
candidates remain (decision 3). A failed query embedding must fall back to the fixed order.
Vectors are pinned or fake; nothing here calls Gemini.
"""

import pytest
from factories.content import make_knowledge_embedding, make_knowledge_item
from sqlalchemy.orm import Session

from app.ai.adapter import EmbeddingTask
from app.ai.fake import FakeEmbeddingProvider, timeout_error
from app.ai.retrieval import RetrievalQuery, retrieve_knowledge
from app.config import get_settings
from app.content.knowledge import DEFAULT_EMBEDDING_MODEL
from app.content.models import (
    EMBEDDING_DIMENSION,
    IndustryProfileKey,
    KnowledgeItem,
    KnowledgeItemStatus,
    SizeProfileKey,
)
from app.core.clock import now

QUERY_TEXT = "manufacturing smb salesforce"
BASE_QUERY = RetrievalQuery(size=None, industry=None, query_text=QUERY_TEXT)


def _vector(position: int) -> list[float]:
    """A unit vector with a single 1.0 at `position`; different positions are orthogonal."""
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[position] = 1.0
    return vector


def _item(
    db: Session, *, position: int = 0, embedded: bool = True, **overrides: object
) -> KnowledgeItem:
    """An approved item, by default with a current vector pointing at `position`."""
    item = make_knowledge_item(
        db, status=KnowledgeItemStatus.APPROVED, approved_at=now(), **overrides
    )
    if embedded:
        make_knowledge_embedding(
            db,
            item=item,
            embedding=_vector(position),
            model_name=DEFAULT_EMBEDDING_MODEL,
        )
    return item


def _retrieve(
    db: Session, query: RetrievalQuery, provider: FakeEmbeddingProvider | None = None
) -> list[KnowledgeItem]:
    """Retrieve with the fake provider and no waiting."""
    return retrieve_knowledge(
        db,
        query,
        provider=provider or FakeEmbeddingProvider(),
        settings=get_settings(),
        sleep=lambda _seconds: None,
    )


def test_returns_approved_embedded_items(db_session: Session) -> None:
    """An approved item with a current vector is retrieved."""
    item = _item(db_session)

    assert _retrieve(db_session, BASE_QUERY) == [item]


def test_excludes_draft_and_retired_items(db_session: Session) -> None:
    """Drafts and retired items never come back, even with a matching vector."""
    kept = _item(db_session)
    draft = make_knowledge_item(db_session)
    make_knowledge_embedding(db_session, item=draft, model_name=DEFAULT_EMBEDDING_MODEL)
    retired = make_knowledge_item(
        db_session, status=KnowledgeItemStatus.RETIRED, retired_at=now(), approved_at=now()
    )
    make_knowledge_embedding(db_session, item=retired, model_name=DEFAULT_EMBEDDING_MODEL)

    assert _retrieve(db_session, BASE_QUERY) == [kept]


def test_excludes_items_without_a_vector(db_session: Session) -> None:
    """Approved but not yet embedded (or failed) means not retrievable."""
    _item(db_session, embedded=False)
    failed = _item(db_session, embedded=False)
    failed.embedding_failed_at = now()
    failed.embedding_error_class = "AiUnavailableError"
    db_session.flush()

    assert _retrieve(db_session, BASE_QUERY) == []


def test_excludes_a_stale_vector_by_hash_or_by_model(db_session: Session) -> None:
    """A vector from older text, or made by another model than configured, is not trusted."""
    fresh = _item(db_session)
    stale_text = _item(db_session, embedded=False)
    make_knowledge_embedding(
        db_session, item=stale_text, model_name=DEFAULT_EMBEDDING_MODEL, content_hash="e" * 64
    )
    other_model = _item(db_session, embedded=False)
    make_knowledge_embedding(db_session, item=other_model, model_name="some-older-model")

    assert _retrieve(db_session, BASE_QUERY) == [fresh]


def test_filters_by_size_and_industry_tags(db_session: Session) -> None:
    """A tagged item matches only its own size and industry; untagged items match everyone."""
    untagged = _item(db_session)
    smb_manufacturing = _item(db_session, size_tags=["smb"], industry_tags=["manufacturing"])
    _item(db_session, size_tags=["enterprise"])  # wrong size
    _item(db_session, industry_tags=["healthcare"])  # wrong industry
    query = RetrievalQuery(
        size=SizeProfileKey.SMB, industry=IndustryProfileKey.MANUFACTURING, query_text="x"
    )

    found = _retrieve(db_session, query)

    assert {item.id for item in found} == {untagged.id, smb_manufacturing.id}


def test_an_unknown_size_or_industry_matches_only_untagged_items(db_session: Session) -> None:
    """A lead with no known size or industry never gets an item meant for a specific segment."""
    untagged = _item(db_session)
    _item(db_session, size_tags=["smb"])
    _item(db_session, industry_tags=["manufacturing"])

    assert _retrieve(db_session, BASE_QUERY) == [untagged]


def test_five_or_fewer_candidates_are_all_returned_without_a_query_embedding(
    db_session: Session,
) -> None:
    """Decision 3: at five candidates nothing is ranked and the provider is never called."""
    items = [_item(db_session, position=index) for index in range(5)]
    provider = FakeEmbeddingProvider()

    found = _retrieve(db_session, BASE_QUERY, provider)

    assert {item.id for item in found} == {item.id for item in items}
    assert provider.calls == []


def test_more_than_five_candidates_are_ranked_by_similarity_and_capped_at_five(
    db_session: Session,
) -> None:
    """Seven candidates: the query is embedded as a QUERY and the five nearest come back."""
    items = [_item(db_session, position=index) for index in range(7)]
    # The query vector equals item 3's vector, so item 3 must rank first; item 6 is orthogonal
    # to it like the rest, so which of the equally distant items fill places 2-5 is not asserted.
    provider = FakeEmbeddingProvider(vectors={QUERY_TEXT: _vector(3)})

    found = _retrieve(db_session, BASE_QUERY, provider)

    assert len(found) == 5
    assert found[0].id == items[3].id
    assert provider.calls[0].task is EmbeddingTask.QUERY
    assert provider.calls[0].text == QUERY_TEXT


def test_ranking_orders_by_cosine_distance(db_session: Session) -> None:
    """Six items at known angles to the query come back nearest first, the farthest dropped."""
    near_to_far = []
    for step in range(6):
        # Item `step` mixes the query direction (position 0) with its own axis; a larger step
        # means a larger angle to the query.
        vector = [0.0] * EMBEDDING_DIMENSION
        vector[0] = 1.0
        vector[step + 1] = float(step)
        item = make_knowledge_item(
            db_session, status=KnowledgeItemStatus.APPROVED, approved_at=now()
        )
        make_knowledge_embedding(
            db_session, item=item, embedding=vector, model_name=DEFAULT_EMBEDDING_MODEL
        )
        near_to_far.append(item)
    provider = FakeEmbeddingProvider(vectors={QUERY_TEXT: _vector(0)})

    found = _retrieve(db_session, BASE_QUERY, provider)

    assert [item.id for item in found] == [item.id for item in near_to_far[:5]]


def test_never_returns_more_than_the_limit(db_session: Session) -> None:
    """Even with twelve candidates the result is capped at five."""
    for index in range(12):
        _item(db_session, position=index)

    assert len(_retrieve(db_session, BASE_QUERY)) == 5


def test_a_failed_query_embedding_falls_back_to_the_five_newest_approvals(
    db_session: Session,
) -> None:
    """Decision 3 fallback: when ranking fails, return the newest five instead of failing."""
    items = []
    for index in range(7):
        item = make_knowledge_item(
            db_session,
            status=KnowledgeItemStatus.APPROVED,
            approved_at=now(),
        )
        item.approved_at = now().replace(microsecond=index)  # strictly increasing approval times
        make_knowledge_embedding(
            db_session, item=item, embedding=_vector(index), model_name=DEFAULT_EMBEDDING_MODEL
        )
        items.append(item)
    db_session.flush()
    provider = FakeEmbeddingProvider(failures=[timeout_error()] * 10)

    found = _retrieve(db_session, BASE_QUERY, provider)

    assert [item.id for item in found] == [item.id for item in reversed(items[2:])]


def test_retrieval_sends_only_the_given_query_text_to_the_provider(
    db_session: Session,
) -> None:
    """Retrieval sends exactly the query text it was given to the provider, nothing more."""
    for index in range(6):
        _item(db_session, position=index)
    provider = FakeEmbeddingProvider()

    _retrieve(
        db_session, RetrievalQuery(None, None, "it_services mid_market sales director"), provider
    )

    assert [call.text for call in provider.calls] == ["it_services mid_market sales director"]


@pytest.mark.parametrize("limit", [1, 3])
def test_a_smaller_limit_is_respected(db_session: Session, limit: int) -> None:
    """The caller may ask for fewer than five items."""
    for index in range(4):
        _item(db_session, position=index)

    found = retrieve_knowledge(
        db_session,
        BASE_QUERY,
        provider=FakeEmbeddingProvider(),
        settings=get_settings(),
        limit=limit,
        sleep=lambda _seconds: None,
    )

    assert len(found) == limit
