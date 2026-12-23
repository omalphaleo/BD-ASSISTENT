"""Local Ollama implementation of the AI provider interface (D-060).

Needed so developers can run AI features against a model on their own machine (AI_PROVIDER=ollama);
adapter.build_provider() returns it, and it speaks Ollama's OpenAI-compatible /v1 API over httpx,
mapping failures onto the adapter's retryable and permanent error kinds like groq.py does.
"""

import re
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.ai.adapter import (
    EmbeddingTask,
    PermanentProviderError,
    ProviderResult,
    TransientProviderError,
)

# Ollama ignores the key, but OpenAI-compatible endpoints expect a bearer token to be present.
OLLAMA_API_KEY = "ollama"
CHAT_COMPLETIONS_PATH = "/chat/completions"
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR_FLOOR = 500
HTTP_REQUEST_TIMEOUT = 408
# Used when the caller asks for no temperature: the same input should give the same answer.
DEFAULT_TEMPERATURE = 0
# Qwen 3 may put its reasoning in the answer text, which would break JSON parsing.
THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


class _Message(BaseModel):
    content: str | None = None


class _Choice(BaseModel):
    message: _Message


class _Usage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class _ChatCompletion(BaseModel):
    """The parts of a chat-completions response this provider reads."""

    choices: list[_Choice] = Field(default_factory=list)
    usage: _Usage | None = None


class OllamaProvider:
    """Calls a local Ollama server's chat-completions API with structured JSON output."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        timeout_seconds: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """Keep the connection settings.

        Args:
            base_url: the OpenAI-compatible root, ending in /v1.
            model: the local model that answers every call.
            timeout_seconds: minimum wait per attempt; local inference is slow.
            transport: replaces the network in tests.
        """
        self._url = base_url.rstrip("/") + CHAT_COMPLETIONS_PATH
        # Callers name hosted models (from settings rows); the adapter reads this to use and log
        # the local model instead.
        self.model_override = model
        self._timeout_seconds = timeout_seconds
        self._transport = transport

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
        """Ask the local model for JSON matching `response_schema` and return the answer text.

        `model` is replaced by the configured local model, and <think> blocks are removed.

        Raises:
            TransientProviderError: timeout, connection error, HTTP 408, 429 or 5xx.
            PermanentProviderError: any other HTTP error (for example a model that was never
                pulled), an unusable address or a response of an unexpected shape.
        """
        body = {
            "model": self.model_override,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": DEFAULT_TEMPERATURE if temperature is None else temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "structured_output",
                    "strict": False,
                    "schema": response_schema,
                },
            },
            "stream": False,
        }
        completion = self._post(body, max(timeout_seconds, self._timeout_seconds))
        text = completion.choices[0].message.content if completion.choices else None
        usage = completion.usage
        return ProviderResult(
            text=THINK_BLOCK.sub("", text or "").strip(),
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )

    def _post(self, body: dict[str, Any], timeout_seconds: float) -> _ChatCompletion:
        """Send one request and map every failure onto the adapter's two error kinds.

        Raises:
            TransientProviderError: a failure worth retrying.
            PermanentProviderError: a failure retrying cannot fix.
        """
        try:
            with httpx.Client(
                timeout=timeout_seconds,
                transport=self._transport,
                # A proxy from the environment must not capture calls to the local machine.
                trust_env=False,
            ) as client:
                response = client.post(
                    self._url,
                    json=body,
                    headers={"Authorization": f"Bearer {OLLAMA_API_KEY}"},
                )
                response.raise_for_status()
            return _ChatCompletion.model_validate_json(response.content)
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            if code in (HTTP_REQUEST_TIMEOUT, HTTP_TOO_MANY_REQUESTS) or (
                code >= HTTP_SERVER_ERROR_FLOOR
            ):
                raise TransientProviderError(f"ollama http {code}") from error
            raise PermanentProviderError(f"ollama http {code}") from error
        except httpx.TransportError as error:
            raise TransientProviderError(type(error).__name__) from error
        except (httpx.InvalidURL, ValidationError) as error:
            raise PermanentProviderError(type(error).__name__) from error

    def embed(
        self,
        *,
        model: str,
        text: str,
        task: EmbeddingTask,
        dimension: int,
        timeout_seconds: float,
    ) -> list[float]:
        """Not supported: the chat model is not an embedding model, so retrieval falls back.

        Raises:
            PermanentProviderError: always.
        """
        raise PermanentProviderError("ollama embeddings are not supported")
