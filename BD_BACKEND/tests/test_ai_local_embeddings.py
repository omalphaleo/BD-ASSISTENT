"""Tests for the local embedding provider and its wiring (T-605); no model is ever downloaded.

Needed because embeddings now run in-process with fastembed: the vector must be a unit-length
list of exactly the stored column size, queries must take the query path (with the bge
instruction) and documents the document path, the model must load once and lazily, and every
failure must surface as a permanent provider error. A fake model stands in for fastembed
everywhere, so these tests need no network, no model files and no database.
"""

import asyncio
import math
import sys
from collections.abc import Iterable, Sequence
from typing import Any

import pytest

from app.ai.adapter import (
    AiUnavailableError,
    EmbeddingTask,
    PermanentProviderError,
    build_embedding_provider,
    embed_text,
)
from app.ai.local_embeddings import (
    BGE_QUERY_INSTRUCTION,
    LocalEmbeddingProvider,
    TextEmbeddingModel,
)
from app.config import DEFAULT_EMBEDDING_MODEL_NAME, get_settings
from app.content.models import EMBEDDING_DIMENSION

MODEL_NAME = "fake/bge"


class FakeTextModel:
    """Stands in for fastembed's TextEmbedding: records which path each text took."""

    def __init__(self, *, size: int = EMBEDDING_DIMENSION, scale: float = 3.0) -> None:
        self.size = size
        self.scale = scale  # not 1, so a test can see that the provider normalises
        self.document_calls: list[list[str]] = []
        self.query_calls: list[list[str]] = []
        self.batch_sizes: list[object] = []
        self.fail_with: Exception | None = None
        self.drop_one = False

    def _vectors(self, texts: Sequence[str]) -> list[list[float]]:
        """One deterministic non-unit vector per text."""
        out = [[self.scale * (1 + len(text) % 7)] + [1.0] * (self.size - 1) for text in texts]
        return out[:-1] if self.drop_one else out

    def embed(self, documents: Iterable[str], **kwargs: Any) -> list[list[float]]:
        """The document path."""
        if self.fail_with is not None:
            raise self.fail_with
        texts = list(documents)
        self.document_calls.append(texts)
        self.batch_sizes.append(kwargs.get("batch_size"))
        return self._vectors(texts)

    def query_embed(self, query: Iterable[str], **kwargs: Any) -> list[list[float]]:
        """The query path."""
        texts = list(query)
        self.query_calls.append(texts)
        self.batch_sizes.append(kwargs.get("batch_size"))
        return self._vectors(texts)


def _provider(model: FakeTextModel, loads: list[int] | None = None) -> LocalEmbeddingProvider:
    """A provider whose loader returns `model` and counts how often it is called."""

    def loader() -> TextEmbeddingModel:
        if loads is not None:
            loads.append(1)
        return model

    return LocalEmbeddingProvider(model_name=MODEL_NAME, loader=loader, batch_size=7)


def _embed(provider: LocalEmbeddingProvider, text: str, task: EmbeddingTask) -> list[float]:
    """One embed call through the public interface."""
    return provider.embed(
        model=MODEL_NAME,
        text=text,
        task=task,
        dimension=EMBEDDING_DIMENSION,
        timeout_seconds=1,
    )


def test_vector_has_the_stored_dimension_and_unit_length() -> None:
    """A model output of any scale comes back as 768 floats with L2 norm 1."""
    vector = _embed(_provider(FakeTextModel()), "hello", EmbeddingTask.DOCUMENT)

    assert len(vector) == EMBEDDING_DIMENSION == 768
    assert all(isinstance(value, float) for value in vector)
    assert math.isclose(math.sqrt(sum(value * value for value in vector)), 1.0, abs_tol=1e-9)


def test_wrong_dimension_is_a_permanent_error() -> None:
    """A model that returns 384 numbers is refused with a permanent error, never stored."""
    provider = _provider(FakeTextModel(size=384))

    with pytest.raises(PermanentProviderError, match="wrong vector size"):
        _embed(provider, "hello", EmbeddingTask.DOCUMENT)


def test_all_zero_vector_is_a_permanent_error() -> None:
    """A zero vector cannot be normalised and is refused."""
    model = FakeTextModel()
    zero = [[0.0] * EMBEDDING_DIMENSION]
    model.embed = lambda documents, **_kw: zero  # type: ignore[method-assign]

    with pytest.raises(PermanentProviderError, match="unusable"):
        _embed(_provider(model), "hello", EmbeddingTask.DOCUMENT)


def test_documents_use_embed_and_queries_use_query_embed_with_the_instruction() -> None:
    """Documents go to embed() unchanged; queries go to query_embed() with the bge instruction."""
    model = FakeTextModel()
    provider = _provider(model)

    _embed(provider, "a stored item", EmbeddingTask.DOCUMENT)
    _embed(provider, "a lead query", EmbeddingTask.QUERY)

    assert model.document_calls == [["a stored item"]]
    assert model.query_calls == [[BGE_QUERY_INSTRUCTION + "a lead query"]]
    assert model.batch_sizes == [7, 7]  # the configured batch size reaches the model


def test_batch_returns_one_unit_vector_per_text_in_order() -> None:
    """embed_batch keeps the input order and normalises every vector."""
    provider = _provider(FakeTextModel())

    vectors = provider.embed_batch(
        ["a", "bb", "ccc"], task=EmbeddingTask.DOCUMENT, dimension=EMBEDDING_DIMENSION
    )

    assert len(vectors) == 3
    assert vectors[0] != vectors[1]
    assert all(math.isclose(sum(v * v for v in vec), 1.0, abs_tol=1e-9) for vec in vectors)
    assert provider.embed_batch([], task=EmbeddingTask.DOCUMENT, dimension=768) == []


def test_model_loads_lazily_and_only_once() -> None:
    """Nothing loads at construction; two calls (and a batch) load the model exactly once."""
    loads: list[int] = []
    provider = _provider(FakeTextModel(), loads)
    assert loads == []

    _embed(provider, "one", EmbeddingTask.DOCUMENT)
    _embed(provider, "two", EmbeddingTask.QUERY)
    provider.embed_batch(["x", "y"], task=EmbeddingTask.DOCUMENT, dimension=EMBEDDING_DIMENSION)

    assert loads == [1]


def test_async_batch_runs_and_matches_the_sync_result() -> None:
    """The async variant returns the same vectors (it only moves the work to a thread)."""
    provider = _provider(FakeTextModel())

    async_result = asyncio.run(
        provider.embed_batch_async(["a", "bb"], task=EmbeddingTask.DOCUMENT, dimension=768)
    )

    assert async_result == provider.embed_batch(
        ["a", "bb"], task=EmbeddingTask.DOCUMENT, dimension=768
    )


def test_a_loader_failure_is_a_permanent_error_without_the_original_message() -> None:
    """Missing model files surface as a permanent error that does not repeat the SDK message."""

    def broken_loader() -> TextEmbeddingModel:
        raise OSError("/secret/path/model.onnx not found")

    provider = LocalEmbeddingProvider(model_name=MODEL_NAME, loader=broken_loader)

    with pytest.raises(PermanentProviderError) as raised:
        _embed(provider, "hello", EmbeddingTask.DOCUMENT)
    assert "secret" not in str(raised.value)


def test_a_runtime_failure_is_a_permanent_error() -> None:
    """An exception inside the model is mapped, not leaked."""
    model = FakeTextModel()
    model.fail_with = RuntimeError("onnx exploded")

    with pytest.raises(PermanentProviderError, match="failed"):
        _embed(_provider(model), "hello", EmbeddingTask.DOCUMENT)


def test_a_wrong_result_count_is_a_permanent_error() -> None:
    """A model that returns fewer vectors than texts is refused."""
    model = FakeTextModel()
    model.drop_one = True

    with pytest.raises(PermanentProviderError, match="wrong count"):
        _embed(_provider(model), "hello", EmbeddingTask.DOCUMENT)


def test_another_model_name_is_refused() -> None:
    """A stored model name this process does not serve is refused (vectors keep honest names)."""
    with pytest.raises(PermanentProviderError, match="not available locally"):
        _provider(FakeTextModel()).embed(
            model="gemini-embedding-001",
            text="hi",
            task=EmbeddingTask.DOCUMENT,
            dimension=EMBEDDING_DIMENSION,
            timeout_seconds=1,
        )


def test_embed_text_maps_the_permanent_error_to_ai_unavailable() -> None:
    """Through the adapter a permanent provider failure is AiUnavailableError, with no retry."""
    model = FakeTextModel()
    model.fail_with = RuntimeError("boom")

    with pytest.raises(AiUnavailableError):
        embed_text(
            provider=_provider(model),
            task="test",
            model=MODEL_NAME,
            text="hello",
            embedding_task=EmbeddingTask.DOCUMENT,
            dimension=EMBEDDING_DIMENSION,
            timeout_seconds=1,
            max_retries=2,
            sleep=lambda _s: None,
        )


def test_embed_text_still_checks_the_dimension_it_asks_for() -> None:
    """A wrong vector size is refused: AiUnavailableError caused by the wrong-size error."""
    model = FakeTextModel(size=EMBEDDING_DIMENSION)

    # The local provider checks the size itself (_to_unit_vector) and raises a permanent error,
    # which the adapter wraps as AiUnavailableError; embed_text returns nothing, so nothing
    # is stored.
    with pytest.raises(AiUnavailableError) as raised:
        embed_text(
            provider=_provider(model),
            task="test",
            model=MODEL_NAME,
            text="hello",
            embedding_task=EmbeddingTask.DOCUMENT,
            dimension=EMBEDDING_DIMENSION - 1,
            timeout_seconds=1,
            max_retries=0,
        )

    cause = raised.value.__cause__
    assert isinstance(cause, PermanentProviderError)
    assert "wrong vector size" in str(cause)


def test_build_embedding_provider_is_shared_and_loads_nothing() -> None:
    """The factory returns one shared local provider per setting set and imports no fastembed."""
    settings = get_settings()

    first = build_embedding_provider(settings)
    second = build_embedding_provider(settings)

    assert first is second
    assert isinstance(first, LocalEmbeddingProvider)
    assert first.model_name == settings.embedding_model_name == DEFAULT_EMBEDDING_MODEL_NAME
    assert "fastembed" not in sys.modules
