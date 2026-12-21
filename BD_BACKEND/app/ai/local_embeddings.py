"""Local embedding provider: fastembed (ONNX) running inside the process, no API key (T-605).

Needed because Groq, the only text provider, has no embeddings endpoint, yet an approved
knowledge item is usable only when it has a vector. This module is the only one that touches the
fastembed SDK (see tests/test_ai_imports.py). LocalEmbeddingProvider implements the `embed`
call of app.ai.adapter.EmbeddingProvider, so ai/embeddings.py and ai/retrieval.py need no other
change. The model is loaded lazily, once per process, on the first call: the API never loads it,
and only the worker (which runs the embedding job and the draft job) does. The module also has a
build-time command, `python -m app.ai.local_embeddings`, which the Docker build runs to check, with
no network, that the model baked into the image loads and fits; it fails the build if not.
"""

import asyncio
import logging
import math
import sys
import threading
from collections.abc import Callable, Iterable, Sequence
from typing import Any, Protocol

from app.ai.adapter import EmbeddingTask, PermanentProviderError
from app.config import (
    DEFAULT_EMBEDDING_BATCH_SIZE,
    DEFAULT_EMBEDDING_MODEL_NAME,
    EMBEDDING_DIMENSION,
)

logger = logging.getLogger("app.ai")

# bge models retrieve best when a short search query carries this instruction and the passages it
# is matched against carry none (the model card of BAAI/bge-base-en-v1.5). fastembed's
# `query_embed` adds no instruction for bge, so it is added here, on the query path only.
BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

# Unit length within this tolerance counts as already normalised.
NORM_TOLERANCE = 1e-6


class TextEmbeddingModel(Protocol):
    """The part of fastembed's TextEmbedding this module uses (so tests can pass a fake)."""

    def embed(self, documents: Iterable[str], **kwargs: Any) -> Iterable[Sequence[float]]:
        """Return one vector per document."""
        ...

    def query_embed(self, query: Iterable[str], **kwargs: Any) -> Iterable[Sequence[float]]:
        """Return one vector per query."""
        ...


# Builds the model; called at most once per provider, on first use.
ModelLoader = Callable[[], TextEmbeddingModel]


def fastembed_loader(
    model_name: str, cache_dir: str | None, *, local_files_only: bool
) -> ModelLoader:
    """Return a loader that builds fastembed's TextEmbedding for `model_name`.

    fastembed is imported inside the loader so that importing this module (and starting the API)
    costs nothing and works where the SDK is absent, for example in unit tests.

    Args:
        model_name: fastembed model id, for example "BAAI/bge-base-en-v1.5".
        cache_dir: where the model files live; None uses fastembed's default location.
        local_files_only: never download; fail when the files are missing (production images).
    """

    def load() -> TextEmbeddingModel:
        from fastembed import TextEmbedding

        return TextEmbedding(
            model_name=model_name, cache_dir=cache_dir, local_files_only=local_files_only
        )

    return load


def _to_unit_vector(raw: Sequence[float], dimension: int) -> list[float]:
    """Turn one model output into a plain list of `dimension` floats of length 1 (L2).

    Raises:
        PermanentProviderError: wrong size, a non-finite number or an all-zero vector. A wrong
            size means the model does not fit the stored column and no retry can fix it.
    """
    values = [float(value) for value in raw]
    if len(values) != dimension:
        raise PermanentProviderError("the local embedding model has the wrong vector size")
    norm = math.sqrt(sum(value * value for value in values))
    if not math.isfinite(norm) or norm == 0.0:
        raise PermanentProviderError("the local embedding model returned an unusable vector")
    if abs(norm - 1.0) <= NORM_TOLERANCE:
        return values
    return [value / norm for value in values]


class LocalEmbeddingProvider:
    """Embeds text with a model that runs in this process (implements `EmbeddingProvider`).

    Args:
        model_name: the model this provider serves; a request for another name is refused.
        loader: builds the model on first use (fastembed in production, a fake in tests).
        batch_size: texts per model batch (memory against speed).
    """

    def __init__(
        self,
        *,
        model_name: str,
        loader: ModelLoader,
        batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    ) -> None:
        self._model_name = model_name
        self._loader = loader
        self._batch_size = batch_size
        self._model: TextEmbeddingModel | None = None
        # Two threads asking at once must not load the (large) model twice.
        self._load_lock = threading.Lock()

    @property
    def model_name(self) -> str:
        """The model this provider serves."""
        return self._model_name

    def _loaded_model(self) -> TextEmbeddingModel:
        """Return the model, loading it on the first call only.

        Raises:
            PermanentProviderError: the files are missing or unreadable. Only the exception
                class is logged: the message could name a path, never text or vectors.
        """
        with self._load_lock:
            if self._model is None:
                try:
                    self._model = self._loader()
                # The SDK raises many unrelated types (I/O, ONNX, value errors); all mean the
                # same here, so they are mapped to one permanent error instead of leaking.
                except Exception as error:
                    logger.warning(
                        "local embedding model not loaded error_class=%s", type(error).__name__
                    )
                    raise PermanentProviderError(
                        "the local embedding model could not be loaded"
                    ) from error
            return self._model

    def embed_batch(
        self, texts: Sequence[str], *, task: EmbeddingTask, dimension: int
    ) -> list[list[float]]:
        """Embed several texts; one unit vector of `dimension` numbers per text, in order.

        Documents go through `embed`. Queries go through `query_embed` with the bge instruction
        in front. Nothing about the texts or the vectors is logged.

        Raises:
            PermanentProviderError: the model could not load, failed while running, or returned
                vectors of the wrong number or size.
        """
        if not texts:
            return []
        model = self._loaded_model()
        try:
            if task is EmbeddingTask.QUERY:
                prompts = [BGE_QUERY_INSTRUCTION + text for text in texts]
                outputs = list(model.query_embed(prompts, batch_size=self._batch_size))
            else:
                outputs = list(model.embed(list(texts), batch_size=self._batch_size))
        except PermanentProviderError:
            raise
        # Same reasoning as loading: any runtime failure of the SDK is permanent for this call.
        except Exception as error:
            logger.warning("local embedding failed error_class=%s", type(error).__name__)
            raise PermanentProviderError("the local embedding model failed") from error
        if len(outputs) != len(texts):
            raise PermanentProviderError("the local embedding model returned the wrong count")
        return [_to_unit_vector(raw, dimension) for raw in outputs]

    async def embed_batch_async(
        self, texts: Sequence[str], *, task: EmbeddingTask, dimension: int
    ) -> list[list[float]]:
        """`embed_batch` for async callers: the CPU work runs in a thread, not on the event loop."""
        return await asyncio.to_thread(self.embed_batch, texts, task=task, dimension=dimension)

    def embed(
        self,
        *,
        model: str,
        text: str,
        task: EmbeddingTask,
        dimension: int,
        timeout_seconds: float,
    ) -> list[float]:
        """Return the unit vector of one text (the `EmbeddingProvider` call).

        `timeout_seconds` is accepted for the interface; local CPU work has no network wait to
        cut short.

        Raises:
            PermanentProviderError: `model` is not the model served here, or see `embed_batch`.
        """
        if model != self._model_name:
            # The stored setting `ai.embedding_model` must name the model this process serves;
            # otherwise vectors would be saved under a name they were not made by.
            raise PermanentProviderError("the requested embedding model is not available locally")
        return self.embed_batch([text], task=task, dimension=dimension)[0]


def verify_model(model_name: str, cache_dir: str | None, dimension: int) -> None:
    """Load the model from `cache_dir` WITHOUT downloading and embed one text.

    Used at Docker build time, after the model was downloaded in an earlier layer. It raises on
    any failure (files missing, model unreadable, wrong vector size), which stops the build with
    a non-zero exit instead of producing an image that cannot embed.
    """
    provider = LocalEmbeddingProvider(
        model_name=model_name,
        loader=fastembed_loader(model_name, cache_dir, local_files_only=True),
    )
    provider.embed(
        model=model_name,
        text="build check",
        task=EmbeddingTask.DOCUMENT,
        dimension=dimension,
        timeout_seconds=0,
    )


if __name__ == "__main__":
    import os

    verify_model(
        os.environ.get("EMBEDDING_MODEL_NAME", DEFAULT_EMBEDDING_MODEL_NAME),
        os.environ.get("EMBEDDING_CACHE_DIR") or None,
        EMBEDDING_DIMENSION,
    )
    sys.stdout.write("embedding model found and verified\n")
