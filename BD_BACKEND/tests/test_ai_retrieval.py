"""Tests for knowledge retrieval on real PostgreSQL with pgvector (M4-A1, D-088, T-618).

Needed because drafting may only use approved knowledge that really fits the lead: retrieval must
consider approved items with a vector made from their current text and the configured model that
match the lead's size and industry, always rank them by cosine similarity, keep only items at or
above the threshold, supply case studies as proof (best two) and solutions as offerings (best
one) with a hard cap of three, supply NOTHING when nothing passes, and fail closed (supply
nothing, never raise) when the query embedding fails. Vectors are pinned; the embedder is fake.
"""

import math

from factories.content import make_knowledge_embedding, make_knowledge_item
from sqlalchemy.orm import Session

from app.ai.fake import FakeEmbeddingProvider, timeout_error
from app.ai.retrieval import (
    REASON_EMBEDDING_FAILED,
    REASON_NO_CANDIDATES,
    REASON_NONE_PASSED,
    KnowledgeRole,
    RetrievalQuery,
    RetrievalResult,
    retrieve_knowledge,
)
from app.config import Settings, get_settings
from app.content.knowledge import DEFAULT_EMBEDDING_MODEL
from app.content.models import (
    EMBEDDING_DIMENSION,
    IndustryProfileKey,
    KnowledgeItem,
    KnowledgeItemStatus,
    KnowledgeItemType,
    SizeProfileKey,
)
from app.core.clock import now

QUERY_TEXT = "manufacturing smb salesforce"
BASE_QUERY = RetrievalQuery(size=None, industry=None, query_text=QUERY_TEXT)


def _vector(similarity: float) -> list[float]:
    """A unit vector whose cosine similarity with the query vector (axis 0) is `similarity`."""
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[0] = similarity
    vector[1] = math.sqrt(1 - similarity**2)
    return vector


def _query_provider(**kwargs: object) -> FakeEmbeddingProvider:
    """A fake embedder that answers the query text with the axis-0 unit vector."""
    failures = kwargs.get("failures", [])
    return FakeEmbeddingProvider(
        failures=failures,  # type: ignore[arg-type]
        vectors={QUERY_TEXT: _vector(1.0)},
    )


def _settings(**overrides: object) -> Settings:
    """The test settings with some retrieval values replaced."""
    return get_settings().model_copy(update=overrides)


def _item(
    db: Session,
    *,
    similarity: float = 0.9,
    embedded: bool = True,
    item_type: KnowledgeItemType = KnowledgeItemType.SOLUTION,
    **overrides: object,
) -> KnowledgeItem:
    """An approved item, by default with a current vector at `similarity` to the query."""
    item = make_knowledge_item(
        db, status=KnowledgeItemStatus.APPROVED, approved_at=now(), type=item_type, **overrides
    )
    if embedded:
        make_knowledge_embedding(
            db, item=item, embedding=_vector(similarity), model_name=DEFAULT_EMBEDDING_MODEL
        )
    return item


def _retrieve(
    db: Session,
    query: RetrievalQuery = BASE_QUERY,
    provider: FakeEmbeddingProvider | None = None,
    settings: Settings | None = None,
) -> RetrievalResult:
    """Retrieve with the fake embedder and no waiting."""
    return retrieve_knowledge(
        db,
        query,
        provider=provider or _query_provider(),
        settings=settings or get_settings(),
        sleep=lambda _seconds: None,
    )


def _ids(result: RetrievalResult) -> list[object]:
    """The supplied item ids, best first within each role, proof first."""
    return [entry.item.id for entry in result.items]


def test_returns_an_approved_embedded_item_that_fits(db_session: Session) -> None:
    """An approved item with a current, similar vector is supplied with its score and role."""
    item = _item(db_session, similarity=0.9)

    result = _retrieve(db_session)

    assert _ids(result) == [item.id]
    assert result.reason is None
    assert result.items[0].role is KnowledgeRole.OFFERING
    assert abs(result.items[0].similarity - 0.9) < 1e-3


def test_excludes_draft_and_retired_items(db_session: Session) -> None:
    """Drafts and retired items never come back, even with a matching vector."""
    kept = _item(db_session)
    draft = make_knowledge_item(db_session)
    make_knowledge_embedding(db_session, item=draft, model_name=DEFAULT_EMBEDDING_MODEL)
    retired = make_knowledge_item(
        db_session, status=KnowledgeItemStatus.RETIRED, approved_at=now(), retired_at=now()
    )
    make_knowledge_embedding(db_session, item=retired, model_name=DEFAULT_EMBEDDING_MODEL)

    assert _ids(_retrieve(db_session)) == [kept.id]


def test_excludes_items_without_a_vector(db_session: Session) -> None:
    """An approved item that has no vector yet cannot be ranked, so it is not supplied."""
    _item(db_session, embedded=False)

    result = _retrieve(db_session)

    assert result.items == ()
    assert result.reason == REASON_NO_CANDIDATES


def test_excludes_a_stale_vector_by_hash_or_by_model(db_session: Session) -> None:
    """A vector from older text, or made by another model than configured, is not trusted."""
    fresh = _item(db_session)
    stale_text = _item(db_session, embedded=False)
    make_knowledge_embedding(
        db_session, item=stale_text, model_name=DEFAULT_EMBEDDING_MODEL, content_hash="e" * 64
    )
    other_model = _item(db_session, embedded=False)
    make_knowledge_embedding(db_session, item=other_model, model_name="some-older-model")

    assert _ids(_retrieve(db_session)) == [fresh.id]


def test_filters_by_size_and_industry_tags(db_session: Session) -> None:
    """A tagged item matches only its own size and industry; untagged items match everyone."""
    untagged = _item(db_session)
    smb_manufacturing = _item(db_session, size_tags=["smb"], industry_tags=["manufacturing"])
    _item(db_session, size_tags=["enterprise"])  # wrong size
    _item(db_session, industry_tags=["healthcare"])  # wrong industry
    query = RetrievalQuery(
        size=SizeProfileKey.SMB, industry=IndustryProfileKey.MANUFACTURING, query_text=QUERY_TEXT
    )

    found = _retrieve(db_session, query, settings=_settings(knowledge_max_offering_items=5))

    assert {entry.item.id for entry in found.items} == {untagged.id, smb_manufacturing.id}


def test_an_unknown_size_or_industry_matches_only_untagged_items(db_session: Session) -> None:
    """A lead with no known size or industry never gets an item meant for a specific segment."""
    untagged = _item(db_session)
    _item(db_session, size_tags=["smb"])
    _item(db_session, industry_tags=["manufacturing"])

    assert _ids(_retrieve(db_session, settings=_settings(knowledge_max_offering_items=5))) == [
        untagged.id
    ]


def test_the_threshold_keeps_items_at_or_above_and_drops_those_below(db_session: Session) -> None:
    """With a 0.45 threshold a 0.5 item is kept and a 0.3 item is dropped; raising it drops both."""
    high = _item(db_session, similarity=0.5, item_type=KnowledgeItemType.CASE_STUDY)
    _item(db_session, similarity=0.3, item_type=KnowledgeItemType.CASE_STUDY)

    assert _ids(_retrieve(db_session, settings=_settings(knowledge_min_similarity=0.45))) == [
        high.id
    ]
    assert _retrieve(db_session, settings=_settings(knowledge_min_similarity=0.6)).items == ()


def test_nothing_is_supplied_when_no_item_passes_the_threshold(db_session: Session) -> None:
    """Candidates exist but none is similar enough: nothing is supplied, with a reason."""
    _item(db_session, similarity=0.1)
    _item(db_session, similarity=0.2, item_type=KnowledgeItemType.CASE_STUDY)

    result = _retrieve(db_session)

    assert result.items == ()
    assert result.reason == REASON_NONE_PASSED


def test_no_candidates_means_no_query_embedding_and_no_items(db_session: Session) -> None:
    """With nothing to rank the embedder is never called."""
    provider = _query_provider()

    result = _retrieve(db_session, provider=provider)

    assert result.items == ()
    assert result.reason == REASON_NO_CANDIDATES
    assert provider.calls == []


def test_a_single_candidate_is_still_ranked_against_the_query(db_session: Session) -> None:
    """The old "five or fewer: return all" shortcut is gone: one candidate is still scored."""
    _item(db_session, similarity=0.9)
    provider = _query_provider()

    _retrieve(db_session, provider=provider)

    assert [call.text for call in provider.calls] == [QUERY_TEXT]


def test_roles_follow_the_item_type_and_the_best_two_proofs_and_one_offering_win(
    db_session: Session,
) -> None:
    """Case studies are proof (best two), solutions are offerings (best one), by similarity."""
    proofs = [
        _item(db_session, similarity=s, item_type=KnowledgeItemType.CASE_STUDY)
        for s in (0.6, 0.9, 0.8)
    ]
    offers = [_item(db_session, similarity=s) for s in (0.7, 0.95)]

    result = _retrieve(db_session)

    assert _ids(result) == [proofs[1].id, proofs[2].id, offers[1].id]
    assert [entry.role for entry in result.items] == [
        KnowledgeRole.PROOF,
        KnowledgeRole.PROOF,
        KnowledgeRole.OFFERING,
    ]


def test_the_per_role_counts_come_from_settings(db_session: Session) -> None:
    """Setting the proof count to 1 and the offering count to 0 supplies one proof item only."""
    proof = _item(db_session, similarity=0.9, item_type=KnowledgeItemType.CASE_STUDY)
    _item(db_session, similarity=0.8, item_type=KnowledgeItemType.CASE_STUDY)
    _item(db_session, similarity=0.95)

    result = _retrieve(
        db_session,
        settings=_settings(knowledge_max_proof_items=1, knowledge_max_offering_items=0),
    )

    assert _ids(result) == [proof.id]


def test_never_more_than_three_items_in_total(db_session: Session) -> None:
    """Even with five proof and five offering slots configured, only three items are supplied."""
    for similarity in (0.9, 0.8, 0.7, 0.6):
        _item(db_session, similarity=similarity, item_type=KnowledgeItemType.CASE_STUDY)
        _item(db_session, similarity=similarity)

    result = _retrieve(
        db_session,
        settings=_settings(knowledge_max_proof_items=5, knowledge_max_offering_items=5),
    )

    assert len(result.items) == 3
    assert [entry.role for entry in result.items][:2] == [KnowledgeRole.PROOF] * 2


def test_a_failed_query_embedding_supplies_nothing_and_does_not_raise(
    db_session: Session,
) -> None:
    """If the embedder is down nothing is supplied (no "newest items" fallback) and no error."""
    _item(db_session, similarity=0.99)
    provider = _query_provider(failures=[timeout_error()] * 10)

    result = _retrieve(db_session, provider=provider)

    assert result.items == ()
    assert result.reason == REASON_EMBEDDING_FAILED


def test_retrieval_sends_only_the_given_query_text_to_the_provider(db_session: Session) -> None:
    """Retrieval sends exactly the query text it was given to the provider, nothing more."""
    _item(db_session)
    provider = FakeEmbeddingProvider()

    _retrieve(
        db_session, RetrievalQuery(None, None, "it_services mid_market sales director"), provider
    )

    assert [call.text for call in provider.calls] == ["it_services mid_market sales director"]
