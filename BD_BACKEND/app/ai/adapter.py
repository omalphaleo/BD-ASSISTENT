"""Provider-neutral AI adapter: one function that returns schema-validated JSON (M3-A6, D-060).

Needed so no other module talks to a model provider (ai-adapter rule). Services call
generate_structured() with a prompt ID and version from PROMPT.md and get back a validated
Pydantic object, or one of two errors: AiUnavailableError (provider down, slow, rate limited or
not configured) and AiInvalidOutputError (the answer was not valid JSON for the schema, which is
a failure and never text to use). The adapter retries only transient failures, a bounded number
of times with exponential backoff and jitter (plan section 9), and logs prompt ID, version, model,
latency and token counts, never the prompt or the answer, because those can hold lead data.
The one exception is the Markdown request log (core/ai_request_logger.py, T-686), which keeps
each generate_structured() answer and error in a local file.
embed_text() (M4-A1) is the same contract for embedding vectors: bounded retries, a size check
and a log line without the text.
"""

import json
import logging
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from app.config import AiProviderName, Settings
from app.core.ai_request_logger import log_ai_request

logger = logging.getLogger("app.ai")

# First retry waits about this long; later retries double it. Jitter scales each wait by 0.5-1.5
# so several callers do not retry in step.
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_FACTOR = 2
JITTER_LOW = 0.5
JITTER_SPAN = 1.0


class AiError(Exception):
    """Base class of every failure the adapter reports to its callers."""


class AiUnavailableError(AiError):
    """The provider could not answer: not configured, timed out, rate limited or down."""


class AiInvalidOutputError(AiError):
    """The provider answered, but not with JSON that matches the expected schema."""


class AiDraftAttemptsExhaustedError(AiInvalidOutputError):
    """Every allowed draft was unusable, so the caller must not redraft again (T-697)."""


class TransientProviderError(Exception):
    """Raised by a provider for a failure worth retrying (timeout, 429, 5xx).

    `retry_after_seconds` is how long the provider said to wait (rate limits), or None.
    `daily_limit` is True when the provider said a per-day limit was reached (T-668).
    """

    def __init__(
        self,
        message: str = "",
        *,
        retry_after_seconds: float | None = None,
        daily_limit: bool = False,
    ) -> None:
        """Keep the optional wait hint (T-623) and the daily-limit flag next to the message."""
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.daily_limit = daily_limit


class PermanentProviderError(Exception):
    """Raised by a provider for a failure retrying cannot fix (bad key, rejected request)."""


@dataclass(frozen=True)
class PromptRef:
    """The prompt a call uses: its ID and version in PROMPT.md. Every call must name one."""

    id: str
    version: int


@dataclass(frozen=True)
class ProviderResult:
    """What a provider returns: the answer text and the token counts it reported."""

    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class StructuredResult[OutputT: BaseModel]:
    """A validated answer plus the facts worth showing or auditing about the call."""

    output: OutputT
    model: str
    prompt: PromptRef


class GenerationTask(StrEnum):
    """The kinds of call a provider may tune its own parameters for."""

    EMAIL_CLASSIFICATION = "email_classification"
    EMAIL_COMPOSITION = "email_composition"
    EMAIL_SEQUENCE_DRAFT = "email_sequence_draft"


@dataclass(frozen=True)
class GenerationOptions:
    """What a caller says about a call, in terms that hold for any provider and model.

    Attributes:
        task: the kind of call.
        complex_reply: the user asked for more careful reasoning on this one request.
    """

    task: GenerationTask
    complex_reply: bool = False


class AiProvider(Protocol):
    """What a model provider must offer. Groq, Ollama and the test fake implement it."""

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        user_content: str,
        response_schema: dict[str, Any],
        timeout_seconds: float,
        temperature: float | None = None,
        options: GenerationOptions | None = None,
    ) -> ProviderResult:
        """Return the model's JSON answer text.

        `temperature` None means the provider's repeatable default (0), used by search; drafting
        passes a higher value so emails to similar leads do not read the same (M4-A4).
        `options` names the task, so a provider can apply its own parameters for it; a
        provider without any ignores it.

        Raises:
            TransientProviderError: timeout, rate limit or server error (the adapter retries).
            PermanentProviderError: any failure that retrying cannot fix.
        """
        ...

    def embed(
        self,
        *,
        model: str,
        text: str,
        task: "EmbeddingTask",
        dimension: int,
        timeout_seconds: float,
    ) -> list[float]:
        """Return the embedding vector of `text`, `dimension` numbers long (M4-A1).

        Raises:
            TransientProviderError: timeout, rate limit or server error (the adapter retries).
            PermanentProviderError: any failure that retrying cannot fix.
        """
        ...


class EmbeddingTask(StrEnum):
    """What a vector is for: providers tune it differently for stored items and for searches."""

    DOCUMENT = "document"
    QUERY = "query"


class EmbeddingProvider(Protocol):
    """What an embedding provider must offer: one call. The local fastembed model implements it.

    Kept apart from AiProvider on purpose: text generation stays on Groq, which has no
    embeddings, so the two are built, configured and faked separately (T-605).
    """

    def embed(
        self,
        *,
        model: str,
        text: str,
        task: EmbeddingTask,
        dimension: int,
        timeout_seconds: float,
    ) -> list[float]:
        """Return the embedding vector of `text`, `dimension` numbers long.

        Raises:
            TransientProviderError: a failure worth retrying (the adapter retries).
            PermanentProviderError: any failure that retrying cannot fix.
        """
        ...


def _backoff_seconds(retry_number: int) -> float:
    """Wait before retry number `retry_number` (0-based): exponential, with jitter."""
    base = BACKOFF_BASE_SECONDS * (BACKOFF_FACTOR**retry_number)
    return base * (JITTER_LOW + random.random() * JITTER_SPAN)  # noqa: S311 - not security related


def build_provider(settings: Settings) -> AiProvider:
    """Return the provider chosen by AI_PROVIDER: Groq (default) or a local Ollama.

    Raises:
        AiUnavailableError: Groq is chosen and no GROQ_API_KEY is set, so AI features are off.
    """
    if settings.ai_provider == AiProviderName.OLLAMA:
        from app.ai.ollama import OllamaProvider

        return OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            timeout_seconds=settings.ollama_timeout_seconds,
        )
    if settings.groq_api_key is None or not settings.groq_api_key.get_secret_value():
        raise AiUnavailableError("GROQ_API_KEY is not set")
    # Imported here so the SDK loads only when AI is really used, and only app/ai/groq.py
    # ever imports it.
    from app.ai.groq import GroqProvider

    return GroqProvider(api_key=settings.groq_api_key.get_secret_value())


# One shared provider per distinct configuration, so the model is loaded once per process.
_EMBEDDING_PROVIDERS: dict[tuple[str, str, str | None, int, bool], EmbeddingProvider] = {}
_EMBEDDING_PROVIDERS_LOCK = threading.Lock()


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Return the configured embedding provider (local fastembed); cheap, loads nothing.

    The same instance is returned for the same settings, and it loads its model lazily on the
    first embed call, so building one in the API process costs nothing. Every embedding call
    site (the embedding job and the retrieval query) uses this, never build_provider.

    Raises:
        AiUnavailableError: the configured provider name is not supported.
    """
    if settings.embedding_provider != "local":
        raise AiUnavailableError("unknown embedding provider")
    key = (
        settings.embedding_provider,
        settings.embedding_model_name,
        settings.embedding_cache_dir,
        settings.embedding_batch_size,
        settings.embedding_local_files_only,
    )
    with _EMBEDDING_PROVIDERS_LOCK:
        provider = _EMBEDDING_PROVIDERS.get(key)
        if provider is None:
            # Imported here so the SDK module loads only when embeddings are really used, and
            # only app/ai/local_embeddings.py ever imports fastembed.
            from app.ai.local_embeddings import LocalEmbeddingProvider, fastembed_loader

            provider = LocalEmbeddingProvider(
                model_name=settings.embedding_model_name,
                loader=fastembed_loader(
                    settings.embedding_model_name,
                    settings.embedding_cache_dir,
                    local_files_only=settings.embedding_local_files_only,
                ),
                batch_size=settings.embedding_batch_size,
            )
            _EMBEDDING_PROVIDERS[key] = provider
        return provider


def generate_structured[OutputT: BaseModel](
    *,
    provider: AiProvider,
    task: str,
    prompt: PromptRef,
    model: str,
    system_prompt: str,
    user_content: str,
    response_schema: dict[str, Any],
    output_model: type[OutputT],
    timeout_seconds: float,
    max_retries: int,
    sleep: Callable[[float], None] = time.sleep,
    temperature: float | None = None,
    options: GenerationOptions | None = None,
) -> StructuredResult[OutputT]:
    """Call the provider and return its answer validated against `output_model`.

    Args:
        provider: the model provider to call.
        task: short task name for the logs, for example "nl_search".
        prompt: the PROMPT.md ID and version this call uses.
        model: provider model name (configuration, not code).
        system_prompt: fixed instructions; never contains lead data.
        user_content: the allow-listed payload as text.
        response_schema: JSON schema the provider is asked to follow.
        output_model: Pydantic model the answer must validate against.
        timeout_seconds: limit for one attempt.
        max_retries: extra attempts after the first for transient failures only.
        sleep: waiting function; tests pass a no-op so they do not wait.
        temperature: sampling temperature, or None for the provider's repeatable default.
        options: the task kind a provider may tune for, or None.

    Raises:
        AiUnavailableError: every attempt failed with a transient or permanent provider error.
        AiInvalidOutputError: the answer was not valid JSON for `output_model`. Not retried:
            asking again is a new cost and the user can simply try again.
    """
    # A local provider answers with its own model whatever was asked for, so the log and the
    # result must name the model that really ran (D-060).
    model = getattr(provider, "model_override", None) or model
    attempts = 0
    started = time.perf_counter()
    while True:
        attempts += 1
        try:
            result = provider.generate(
                model=model,
                system_prompt=system_prompt,
                user_content=user_content,
                response_schema=response_schema,
                timeout_seconds=timeout_seconds,
                temperature=temperature,
                options=options,
            )
            break
        except TransientProviderError as error:
            if attempts > max_retries:
                _log(task, prompt, model, started, attempts, error_class=type(error).__name__)
                _record(task, model, started, attempts, error=error)
                raise AiUnavailableError("the AI provider did not answer in time") from error
            sleep(_backoff_seconds(attempts - 1))
        except PermanentProviderError as error:
            _log(task, prompt, model, started, attempts, error_class=type(error).__name__)
            _record(task, model, started, attempts, error=error)
            raise AiUnavailableError("the AI provider rejected the request") from error

    try:
        output = output_model.model_validate(json.loads(result.text))
    except (json.JSONDecodeError, ValidationError) as error:
        # Only the error class is logged: the text of the answer may echo the sentence typed.
        _log(task, prompt, model, started, attempts, error_class=type(error).__name__)
        _record(task, model, started, attempts, response=result.text, error=error)
        raise AiInvalidOutputError("the AI answer did not match the expected format") from error

    _log(
        task,
        prompt,
        model,
        started,
        attempts,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
    )
    _record(task, model, started, attempts, response=result.text)
    return StructuredResult(output=output, model=model, prompt=prompt)


def _record(
    task: str,
    model: str,
    started: float,
    attempts: int,
    *,
    response: str | None = None,
    error: BaseException | None = None,
) -> None:
    """Add this request to the Markdown request log."""
    log_ai_request(
        task=task,
        model=model,
        attempts=attempts,
        seconds=time.perf_counter() - started,
        response=response,
        error=error,
    )


def embed_text(
    *,
    provider: EmbeddingProvider,
    task: str,
    model: str,
    text: str,
    embedding_task: EmbeddingTask,
    dimension: int,
    timeout_seconds: float,
    max_retries: int,
    sleep: Callable[[float], None] = time.sleep,
) -> list[float]:
    """Embed `text` through the provider and return a vector of exactly `dimension` numbers.

    Retries only transient failures, a bounded number of times with backoff and jitter, like
    generate_structured. Logs the task, model, latency and attempts, never the text (it can hold
    lead or knowledge-base wording).

    Args:
        provider: the model provider to call.
        task: short task name for the logs, for example "embed_knowledge_item".
        model: provider embedding model name (configuration, not code).
        text: what to embed.
        embedding_task: DOCUMENT for stored items, QUERY for a search vector.
        dimension: the vector size the database column requires.
        timeout_seconds: limit for one attempt.
        max_retries: extra attempts after the first for transient failures only.
        sleep: waiting function; tests pass a no-op so they do not wait.

    Raises:
        AiUnavailableError: every attempt failed with a transient or permanent provider error.
        AiInvalidOutputError: the provider answered with a vector of the wrong size.
    """
    attempts = 0
    started = time.perf_counter()
    prompt = PromptRef(id=f"embedding.{embedding_task}", version=0)
    while True:
        attempts += 1
        try:
            vector = provider.embed(
                model=model,
                text=text,
                task=embedding_task,
                dimension=dimension,
                timeout_seconds=timeout_seconds,
            )
            break
        except TransientProviderError as error:
            if attempts > max_retries:
                _log(task, prompt, model, started, attempts, error_class=type(error).__name__)
                raise AiUnavailableError("the AI provider did not answer in time") from error
            sleep(_backoff_seconds(attempts - 1))
        except PermanentProviderError as error:
            _log(task, prompt, model, started, attempts, error_class=type(error).__name__)
            raise AiUnavailableError("the AI provider rejected the request") from error

    if len(vector) != dimension:
        # A wrong size would be rejected by the database anyway; fail with a clear class first.
        _log(task, prompt, model, started, attempts, error_class="WrongDimension")
        raise AiInvalidOutputError("the embedding has the wrong size")
    _log(task, prompt, model, started, attempts)
    return vector


def _log(
    task: str,
    prompt: PromptRef,
    model: str,
    started: float,
    attempts: int,
    *,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    error_class: str | None = None,
) -> None:
    """Write one structured log line about a call: facts only, never the prompt or the answer."""
    logger.info(
        "ai_call",
        extra={
            "task": task,
            "prompt_id": prompt.id,
            "prompt_version": prompt.version,
            "model": model,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "attempts": attempts,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "error_class": error_class,
        },
    )
