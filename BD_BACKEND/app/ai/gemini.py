"""Gemini implementation of the AI provider interface (M3-A6, D-056, D-060).

Needed because this is the one place that imports the google-genai SDK (ai-adapter rule); the
rest of the app only sees AiProvider. It asks for JSON that follows the supplied schema and
maps SDK errors onto the adapter's two kinds: retryable (timeout, 429, 5xx) and permanent
(rejected key or request). embed() (M4-A1) does the same for embedding vectors. It is not
exercised by automated tests, which use FakeProvider and FakeEmbeddingProvider; it is checked by
hand with a free-tier key on test data (D-062).
"""

from typing import Any

from google import genai
from google.genai import errors, types

from app.ai.adapter import (
    EmbeddingTask,
    PermanentProviderError,
    ProviderResult,
    TransientProviderError,
)

# Gemini tunes a vector for what it will be used for: stored items versus search queries.
EMBED_TASK_TYPES = {
    EmbeddingTask.DOCUMENT: "RETRIEVAL_DOCUMENT",
    EmbeddingTask.QUERY: "RETRIEVAL_QUERY",
}
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR_FLOOR = 500
HTTP_REQUEST_TIMEOUT = 408
MS_PER_SECOND = 1000
# Used when the caller asks for no temperature: the same input should give the same answer.
DEFAULT_TEMPERATURE = 0


class GeminiProvider:
    """Calls Gemini's generate-content API with structured JSON output."""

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
            TransientProviderError: timeout, HTTP 408, 429 or 5xx.
            PermanentProviderError: any other API error (for example an invalid key).
        """
        client = genai.Client(
            api_key=self._api_key,
            http_options=types.HttpOptions(timeout=int(timeout_seconds * MS_PER_SECOND)),
        )
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_json_schema=response_schema,
            # Search should be repeatable, not creative; only writing asks for more.
            temperature=DEFAULT_TEMPERATURE if temperature is None else temperature,
        )
        try:
            response = client.models.generate_content(
                model=model, contents=user_content, config=config
            )
        except errors.APIError as error:
            code = error.code
            if code in (HTTP_REQUEST_TIMEOUT, HTTP_TOO_MANY_REQUESTS) or (
                isinstance(code, int) and code >= HTTP_SERVER_ERROR_FLOOR
            ):
                raise TransientProviderError(f"gemini http {code}") from error
            raise PermanentProviderError(f"gemini http {code}") from error
        except Exception as error:  # noqa: BLE001 - the SDK raises transport errors of many types
            # Network and timeout failures come from the HTTP layer, not from APIError.
            raise TransientProviderError(type(error).__name__) from error

        usage = response.usage_metadata
        return ProviderResult(
            text=response.text or "",
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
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
        """Return the embedding of `text` at the requested size.

        Raises:
            TransientProviderError: timeout, HTTP 408, 429 or 5xx.
            PermanentProviderError: any other API error, or an answer with no vector.
        """
        client = genai.Client(
            api_key=self._api_key,
            http_options=types.HttpOptions(timeout=int(timeout_seconds * MS_PER_SECOND)),
        )
        config = types.EmbedContentConfig(
            task_type=EMBED_TASK_TYPES[task], output_dimensionality=dimension
        )
        try:
            response = client.models.embed_content(model=model, contents=text, config=config)
        except errors.APIError as error:
            code = error.code
            if code in (HTTP_REQUEST_TIMEOUT, HTTP_TOO_MANY_REQUESTS) or (
                isinstance(code, int) and code >= HTTP_SERVER_ERROR_FLOOR
            ):
                raise TransientProviderError(f"gemini http {code}") from error
            raise PermanentProviderError(f"gemini http {code}") from error
        except Exception as error:  # noqa: BLE001 - the SDK raises transport errors of many types
            raise TransientProviderError(type(error).__name__) from error

        embeddings = response.embeddings
        if not embeddings or not embeddings[0].values:
            raise PermanentProviderError("gemini returned no embedding")
        # Cosine distance (used by retrieval) ignores length, so the reduced-size vector needs
        # no extra normalising here.
        return list(embeddings[0].values)
