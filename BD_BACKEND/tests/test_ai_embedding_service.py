"""Tests for embed_text, the embedding service and the generate_embedding task (M4-A1).

Needed because an item is retrievable only when approved AND embedded (D-088): the service must
store the vector with model, size and hash, never twice, never for text that is no longer
approved, and must record failures (class name only) so admins can see them. Only the fake
provider is used; nothing here calls Gemini. Runs on real PostgreSQL with pgvector.
"""

import uuid
from types import SimpleNamespace

import pytest
from factories.content import make_knowledge_embedding, make_knowledge_item
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import tasks as ai_tasks
from app.ai.adapter import (
    AiInvalidOutputError,
    AiUnavailableError,
    EmbeddingTask,
    embed_text,
)
from app.ai.embeddings import EmbeddingOutcome, embed_knowledge_item, mark_embedding_failed
from app.ai.fake import (
    FakeEmbeddingProvider,
    FakeProvider,
    fake_vector,
    rejected_error,
    server_error,
    timeout_error,
)
from app.config import get_settings
from app.content.knowledge import (
    DEFAULT_EMBEDDING_MODEL,
    EMBEDDING_MODEL_SETTING_KEY,
    embedding_input,
)
from app.content.models import (
    EMBEDDING_DIMENSION,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
)
from app.core.clock import now
from app.core.models import Setting

SECRET_TEXT = "confidential-pricing-wording"


def _approved_item(db: Session, **overrides: object) -> KnowledgeItem:
    """An approved item without a vector."""
    return make_knowledge_item(
        db, status=KnowledgeItemStatus.APPROVED, approved_at=now(), **overrides
    )


def _embed(db: Session, item: KnowledgeItem, provider: FakeEmbeddingProvider) -> EmbeddingOutcome:
    """Run the service with the fake provider and no waiting between retries."""
    return embed_knowledge_item(
        db, item.id, provider=provider, settings=get_settings(), sleep=lambda _seconds: None
    )


def test_embed_text_returns_the_vector_and_asks_for_the_requested_size() -> None:
    """The adapter passes the model, task and dimension through and returns the vector."""
    provider = FakeEmbeddingProvider()

    vector = embed_text(
        provider=provider,
        task="test",
        model="m",
        text="hello",
        embedding_task=EmbeddingTask.QUERY,
        dimension=EMBEDDING_DIMENSION,
        timeout_seconds=5,
        max_retries=0,
    )

    assert vector == fake_vector("hello", EMBEDDING_DIMENSION)
    call = provider.calls[0]
    assert (call.model, call.task, call.dimension) == (
        "m",
        EmbeddingTask.QUERY,
        EMBEDDING_DIMENSION,
    )


def test_embed_text_retries_transient_failures_then_succeeds() -> None:
    """A timeout and a 5xx are retried within the limit; the third try returns the vector."""
    provider = FakeEmbeddingProvider(failures=[timeout_error(), server_error()])

    vector = embed_text(
        provider=provider,
        task="test",
        model="m",
        text="hello",
        embedding_task=EmbeddingTask.DOCUMENT,
        dimension=EMBEDDING_DIMENSION,
        timeout_seconds=5,
        max_retries=2,
        sleep=lambda _seconds: None,
    )

    assert len(vector) == EMBEDDING_DIMENSION
    assert len(provider.calls) == 3


def test_embed_text_gives_up_after_the_retry_limit() -> None:
    """With max_retries=1 two failures raise AiUnavailableError after exactly two calls."""
    provider = FakeEmbeddingProvider(failures=[timeout_error(), timeout_error(), timeout_error()])

    with pytest.raises(AiUnavailableError):
        embed_text(
            provider=provider,
            task="test",
            model="m",
            text="hello",
            embedding_task=EmbeddingTask.DOCUMENT,
            dimension=EMBEDDING_DIMENSION,
            timeout_seconds=5,
            max_retries=1,
            sleep=lambda _seconds: None,
        )

    assert len(provider.calls) == 2


def test_embed_text_does_not_retry_a_permanent_failure() -> None:
    """A rejected request (for example a bad key) raises at once without a second call."""
    provider = FakeEmbeddingProvider(failures=[rejected_error()])

    with pytest.raises(AiUnavailableError):
        embed_text(
            provider=provider,
            task="test",
            model="m",
            text="hello",
            embedding_task=EmbeddingTask.DOCUMENT,
            dimension=EMBEDDING_DIMENSION,
            timeout_seconds=5,
            max_retries=3,
            sleep=lambda _seconds: None,
        )

    assert len(provider.calls) == 1


def test_embed_text_rejects_a_vector_of_the_wrong_size() -> None:
    """A provider answer that is not `dimension` long is AiInvalidOutputError, not stored."""
    provider = FakeEmbeddingProvider(vectors={"hello": [0.1, 0.2]})

    with pytest.raises(AiInvalidOutputError):
        embed_text(
            provider=provider,
            task="test",
            model="m",
            text="hello",
            embedding_task=EmbeddingTask.DOCUMENT,
            dimension=EMBEDDING_DIMENSION,
            timeout_seconds=5,
            max_retries=0,
        )


def test_the_generate_only_fake_refuses_to_embed() -> None:
    """FakeProvider (generate tests) raises if embedding is attempted, so misuse is loud."""
    with pytest.raises(NotImplementedError):
        FakeProvider(outcomes=[{}]).embed(
            model="m", text="t", task=EmbeddingTask.QUERY, dimension=3, timeout_seconds=1
        )


def test_service_stores_the_vector_with_model_dimension_and_hash(db_session: Session) -> None:
    """An approved item gets one vector row recording the model, size and text hash."""
    item = _approved_item(db_session)
    provider = FakeEmbeddingProvider()

    outcome = _embed(db_session, item, provider)

    assert outcome is EmbeddingOutcome.EMBEDDED
    row = db_session.scalars(select(KnowledgeEmbedding)).one()
    assert row.knowledge_item_id == item.id
    assert row.model_name == DEFAULT_EMBEDDING_MODEL
    assert row.dimension == EMBEDDING_DIMENSION
    assert row.content_hash == item.content_hash
    assert provider.calls[0].task is EmbeddingTask.DOCUMENT
    assert provider.calls[0].text == embedding_input(item)


def test_service_is_idempotent(db_session: Session) -> None:
    """A second run for the same text and model makes no provider call and adds no row."""
    item = _approved_item(db_session)
    provider = FakeEmbeddingProvider()
    _embed(db_session, item, provider)

    outcome = _embed(db_session, item, provider)

    assert outcome is EmbeddingOutcome.ALREADY_CURRENT
    assert len(provider.calls) == 1
    assert len(list(db_session.scalars(select(KnowledgeEmbedding)))) == 1


def test_service_uses_the_model_from_settings_and_re_embeds_when_it_changes(
    db_session: Session,
) -> None:
    """Changing ai.embedding_model makes the old vector stale; the next run replaces it."""
    item = _approved_item(db_session)
    provider = FakeEmbeddingProvider()
    _embed(db_session, item, provider)
    db_session.add(Setting(key=EMBEDDING_MODEL_SETTING_KEY, value="custom-embedding-model"))
    db_session.flush()

    outcome = _embed(db_session, item, provider)

    assert outcome is EmbeddingOutcome.EMBEDDED
    assert provider.calls[-1].model == "custom-embedding-model"
    row = db_session.scalars(select(KnowledgeEmbedding)).one()  # replaced, not duplicated
    assert row.model_name == "custom-embedding-model"


def test_service_replaces_a_stale_vector_when_the_text_changed(db_session: Session) -> None:
    """A vector whose hash no longer matches the item is overwritten with a fresh one."""
    item = _approved_item(db_session)
    make_knowledge_embedding(
        db_session, item=item, model_name=DEFAULT_EMBEDDING_MODEL, content_hash="c" * 64
    )

    outcome = _embed(db_session, item, FakeEmbeddingProvider())

    assert outcome is EmbeddingOutcome.EMBEDDED
    assert db_session.scalars(select(KnowledgeEmbedding)).one().content_hash == item.content_hash


@pytest.mark.parametrize("status", [KnowledgeItemStatus.DRAFT, KnowledgeItemStatus.RETIRED])
def test_service_skips_items_that_are_not_approved(
    db_session: Session, status: KnowledgeItemStatus
) -> None:
    """A draft or retired item is never embedded (and the provider is never called)."""
    item = make_knowledge_item(
        db_session,
        status=status,
        retired_at=now() if status is KnowledgeItemStatus.RETIRED else None,
    )
    provider = FakeEmbeddingProvider()

    assert _embed(db_session, item, provider) is EmbeddingOutcome.SKIPPED
    assert provider.calls == []


def test_service_skips_a_missing_item(db_session: Session) -> None:
    """An unknown item ID (deleted meanwhile) is skipped without an error."""
    outcome = embed_knowledge_item(
        db_session, uuid.uuid4(), provider=FakeEmbeddingProvider(), settings=get_settings()
    )

    assert outcome is EmbeddingOutcome.SKIPPED


def test_service_discards_the_vector_if_the_item_was_edited_during_the_call(
    db_session: Session,
) -> None:
    """If the text changes while the provider works, the stale vector is not stored."""
    item = _approved_item(db_session)

    class EditingProvider(FakeEmbeddingProvider):
        """Edits the item (as another session would) while the 'slow' provider call runs."""

        def embed(self, **kwargs):  # type: ignore[no-untyped-def]
            item.content_hash = "d" * 64
            db_session.flush()
            return super().embed(**kwargs)

    outcome = _embed(db_session, item, EditingProvider())

    assert outcome is EmbeddingOutcome.SKIPPED
    assert db_session.scalars(select(KnowledgeEmbedding)).first() is None


def test_provider_failure_leaves_no_vector_and_raises(db_session: Session) -> None:
    """When every attempt fails the service raises and the item stays unembedded."""
    item = _approved_item(db_session)
    provider = FakeEmbeddingProvider(failures=[timeout_error()] * 10)

    with pytest.raises(AiUnavailableError):
        _embed(db_session, item, provider)

    assert db_session.scalars(select(KnowledgeEmbedding)).first() is None


def test_mark_failed_records_only_the_class_name(db_session: Session) -> None:
    """The failure columns get a timestamp and the exception class, never a message."""
    item = _approved_item(db_session)

    mark_embedding_failed(db_session, item.id, AiUnavailableError(SECRET_TEXT))

    db_session.refresh(item)
    assert item.embedding_failed_at is not None
    assert item.embedding_error_class == "AiUnavailableError"
    assert SECRET_TEXT not in str(item.embedding_error_class)


def test_mark_failed_ignores_items_that_are_not_approved(db_session: Session) -> None:
    """A draft has no embedding story, so nothing is recorded for it."""
    item = make_knowledge_item(db_session)

    mark_embedding_failed(db_session, item.id, AiUnavailableError("x"))

    db_session.refresh(item)
    assert item.embedding_failed_at is None


def test_a_later_success_clears_the_failure(db_session: Session) -> None:
    """After a failure, a successful run clears the failure columns."""
    item = _approved_item(db_session)
    mark_embedding_failed(db_session, item.id, AiUnavailableError("x"))

    _embed(db_session, item, FakeEmbeddingProvider())

    db_session.refresh(item)
    assert item.embedding_failed_at is None
    assert item.embedding_error_class is None


def _context(attempts: int) -> SimpleNamespace:
    """A stand-in for Procrastinate's JobContext: only job.attempts is read."""
    return SimpleNamespace(job=SimpleNamespace(attempts=attempts))


class _Borrowed:
    """Lets the task use the test session as a context manager without closing it."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *_exc: object) -> None:
        return None


def _run_task(
    monkeypatch: pytest.MonkeyPatch, db_session: Session, item: KnowledgeItem, attempts: int
) -> None:
    """Run the task body against the test session with a provider whose every call times out.

    The task normally opens its own session; here it borrows the test one so it sees the test
    data. The data is committed first because the task rolls back on a failure.
    """
    db_session.commit()
    monkeypatch.setattr(
        ai_tasks,
        "build_embedding_provider",
        lambda _settings: FakeEmbeddingProvider(failures=[timeout_error()] * 20),
    )
    monkeypatch.setattr(ai_tasks, "get_engine", lambda: db_session.get_bind())
    monkeypatch.setattr(ai_tasks, "sessionmaker", lambda **_kwargs: lambda: _Borrowed(db_session))
    # No in-process adapter retries, so the test does not wait for backoff.
    no_retries = get_settings().model_copy(update={"ai_max_retries": 0})
    monkeypatch.setattr(ai_tasks, "get_settings", lambda: no_retries)
    ai_tasks.generate_embedding.func(_context(attempts), str(item.id))


def test_task_re_raises_before_the_last_attempt_so_procrastinate_retries(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    """On attempt 1 of 3 an AI failure propagates (retry) and the item is not marked failed."""
    item = _approved_item(db_session)

    with pytest.raises(AiUnavailableError):
        _run_task(monkeypatch, db_session, item, attempts=0)

    db_session.refresh(item)
    assert item.embedding_failed_at is None


def test_task_marks_the_item_failed_on_the_last_attempt_and_ends_normally(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    """On the last attempt the failure is recorded and the task returns (no further retry)."""
    item = _approved_item(db_session)

    _run_task(monkeypatch, db_session, item, attempts=ai_tasks.EMBEDDING_MAX_ATTEMPTS - 1)

    db_session.refresh(item)
    assert item.embedding_failed_at is not None
    assert item.embedding_error_class == "AiUnavailableError"
