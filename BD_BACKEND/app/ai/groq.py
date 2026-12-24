"""Groq implementation of the AI provider interface (D-056, D-060).

Needed because this is the one place that imports the groq SDK (ai-adapter rule); the
rest of the app only sees AiProvider. It asks for JSON that follows the supplied schema and
maps SDK errors onto the adapter's two kinds: retryable (timeout, 429, 5xx, connection) and
permanent (rejected key or request). Every request also has a total time limit
(MAX_REQUEST_SECONDS), because the SDK timeout only limits each network step (T-668).
embed() is not supported by Groq and raises PermanentProviderError so retrieval falls back
cleanly to approval order.
"""

import re
import threading
from collections.abc import Callable
from typing import Any

from groq import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    Groq,
    RateLimitError,
)

from app.ai.adapter import (
    EmbeddingTask,
    GenerationOptions,
    PermanentProviderError,
    ProviderResult,
    TransientProviderError,
)
from app.ai.call_logging import logged_llm_call

HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR_FLOOR = 500
HTTP_REQUEST_TIMEOUT = 408
# Used when the caller asks for no temperature: the same input should give the same answer.
DEFAULT_TEMPERATURE = 0
# The longest one request may take from start to finish (T-668).
MAX_REQUEST_SECONDS = 60.0
# Groq words its rate-limit answer like "try again in 6.2s", "1h2m3s" or "500ms".
_TRY_AGAIN = re.compile(r"try again in ((?:\d+(?:\.\d+)?(?:ms|h|m|s))+)", re.IGNORECASE)
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)", re.IGNORECASE)
_UNIT_SECONDS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
# "... on tokens per day (TPD): Limit ..." or "requests per day (RPD)".
_DAILY_LIMIT = re.compile(r"per day|\((?:TPD|RPD)\)", re.IGNORECASE)


def retry_after_hint(error: APIStatusError) -> float | None:
    """Seconds Groq asks us to wait: the retry-after header, else the "try again in" text."""
    header = error.response.headers.get("retry-after") if error.response is not None else None
    if header:
        try:
            return float(header)
        except ValueError:
            pass  # an HTTP-date or junk: fall back to the message text
    match = _TRY_AGAIN.search(str(error.message))
    if match is None:
        return None
    return sum(
        float(amount) * _UNIT_SECONDS[unit.lower()]
        for amount, unit in _DURATION_PART.findall(match.group(1))
    )


def is_daily_limit(error: APIStatusError) -> bool:
    """True when Groq says a per-day limit was reached."""
    return bool(_DAILY_LIMIT.search(str(error.message)))


def within_deadline[ResultT](
    call: Callable[[], ResultT], *, seconds: float, on_timeout: Callable[[], object]
) -> ResultT:
    """Run `call` and give up after `seconds` in total, however the network behaves.

    The call runs in a daemon thread because a blocking request cannot be interrupted; a call that
    is given up is cut off by `on_timeout` (closing the client) and its result is ignored.

    Raises:
        TransientProviderError: the deadline passed.
        Exception: whatever `call` raised.
    """
    outcome: list[tuple[bool, Any]] = []

    def _run() -> None:
        try:
            outcome.append((True, call()))
        except BaseException as error:  # noqa: BLE001 - re-raised in the caller's thread
            outcome.append((False, error))

    worker = threading.Thread(target=_run, name="groq-request", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        on_timeout()
        raise TransientProviderError("RequestDeadlineExceeded")
    succeeded, value = outcome[0]
    if not succeeded:
        raise value
    return value


class GroqProvider:
    """Calls Groq's chat-completions API with structured JSON output."""

    def __init__(self, api_key: str) -> None:
        """Keep the key for the client built per call (the timeout differs per call)."""
        self._api_key = api_key

    @logged_llm_call("groq")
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
        """Ask the model for JSON matching `response_schema` and return the answer text.

        `temperature` None keeps the repeatable default of 0 (search); drafting passes its own.
        `options` is not used: Groq has no task-specific parameters here.

        Raises:
            TransientProviderError: timeout, connection error, HTTP 408, 429 or 5xx.
            PermanentProviderError: any other API error (for example an invalid key).
        """
        client = Groq(
            api_key=self._api_key,
            timeout=timeout_seconds,
            # Retries are handled centrally by app.ai.adapter with backoff and logging.
            max_retries=0,
        )

        def _create() -> Any:
            return client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                temperature=DEFAULT_TEMPERATURE if temperature is None else temperature,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "structured_output",
                        "strict": False,
                        "schema": response_schema,
                    },
                },
            )

        try:
            response = within_deadline(
                _create, seconds=MAX_REQUEST_SECONDS, on_timeout=lambda: client.close()
            )
        except TransientProviderError:
            raise  # the total deadline
        except (APITimeoutError, APIConnectionError) as error:
            raise TransientProviderError(type(error).__name__) from error
        except RateLimitError as error:
            raise TransientProviderError(
                type(error).__name__,
                retry_after_seconds=retry_after_hint(error),
                daily_limit=is_daily_limit(error),
            ) from error
        except APIStatusError as error:
            code = error.status_code
            if code in (HTTP_REQUEST_TIMEOUT, HTTP_TOO_MANY_REQUESTS) or (
                code >= HTTP_SERVER_ERROR_FLOOR
            ):
                raise TransientProviderError(
                    f"groq http {code}", retry_after_seconds=retry_after_hint(error)
                ) from error
            raise PermanentProviderError(f"groq http {code}") from error
        except Exception as error:  # noqa: BLE001 - the SDK raises transport errors of many types
            raise TransientProviderError(type(error).__name__) from error

        choice = response.choices[0] if response.choices else None
        text = choice.message.content if choice and choice.message else None
        usage = response.usage
        return ProviderResult(
            text=text or "",
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )

    def embed(
        self,
        *,
        model: str,
        text: str,
        task: EmbeddingTask,
        dimension: int,
        timeout_seconds: float,
    ) -> list[float]:
        """Groq does not offer an embeddings endpoint; report permanent unavailability."""
        raise PermanentProviderError("groq does not support embeddings")
