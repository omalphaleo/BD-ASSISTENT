"""Groq implementation of the AI provider interface (D-056, D-060).

Needed because this is the one place that imports the groq SDK (ai-adapter rule); the
rest of the app only sees AiProvider. It asks for JSON that follows the supplied schema and
maps SDK errors onto the adapter's two kinds: retryable (timeout, 429, 5xx, connection) and
permanent (rejected key or request). embed() is not supported by Groq and raises
PermanentProviderError so retrieval falls back cleanly to approval order.
"""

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
    PermanentProviderError,
    ProviderResult,
    TransientProviderError,
)

HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR_FLOOR = 500
HTTP_REQUEST_TIMEOUT = 408
# Used when the caller asks for no temperature: the same input should give the same answer.
DEFAULT_TEMPERATURE = 0


class GroqProvider:
    """Calls Groq's chat-completions API with structured JSON output."""

    def __init__(self, api_key: str) -> None:
        """Keep the key for the client built per call (the timeout differs per call)."""
        self._api_key = api_key

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        user_content: str,
        response_schema: dict[str, Any],
        timeout_seconds: float,
        temperature: float | None = None,
    ) -> ProviderResult:
        """Ask the model for JSON matching `response_schema` and return the answer text.

        `temperature` None keeps the repeatable default of 0 (search); drafting passes its own.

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
        try:
            response = client.chat.completions.create(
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
        except (APITimeoutError, APIConnectionError, RateLimitError) as error:
            raise TransientProviderError(type(error).__name__) from error
        except APIStatusError as error:
            code = error.status_code
            if code in (HTTP_REQUEST_TIMEOUT, HTTP_TOO_MANY_REQUESTS) or (
                code >= HTTP_SERVER_ERROR_FLOOR
            ):
                raise TransientProviderError(f"groq http {code}") from error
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
