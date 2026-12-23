"""Local Ollama implementation of the AI provider interface (D-060).

Needed so developers can run AI features against a model on their own machine (AI_PROVIDER=ollama);
adapter.build_provider() returns it, and it speaks Ollama's native /api/chat over httpx (the
only API that accepts context size and sampling options), mapping failures onto the adapter's
retryable and permanent error kinds like groq.py does.
"""

import re
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.adapter import (
    EmbeddingTask,
    PermanentProviderError,
    ProviderResult,
    TransientProviderError,
)
from app.ai.call_logging import logged_llm_call

# Ollama ignores the key, but OpenAI-compatible endpoints expect a bearer token to be present.
OLLAMA_API_KEY = "ollama"
CHAT_PATH = "/api/chat"
# OLLAMA_BASE_URL ends in this OpenAI-compatible prefix; the native API sits beside it.
OPENAI_PATH_SUFFIX = "/v1"
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR_FLOOR = 500
HTTP_REQUEST_TIMEOUT = 408
# Used when the caller asks for no temperature: the same input should give the same answer.
DEFAULT_TEMPERATURE = 0
# Callers ask for hosted-model temperatures (0.5 to 0.7); an 8B model drifts into filler there.
MAX_WRITING_TEMPERATURE = 0.4
# Only for writing calls: penalising repeats would distort JSON answers that must copy values.
WRITING_REPEAT_PENALTY = 1.05
# Ollama's default window silently drops the start of a long prompt. A drafting call is about
# 2,000 tokens before knowledge items and feedback, plus the answer. One value for every task,
# because changing it makes Ollama reload the model.
CONTEXT_TOKENS = 8192
# Upper bound on the answer; three emails as JSON are a few hundred tokens.
MAX_OUTPUT_TOKENS = 2048
# Qwen 3 may put its reasoning in the answer text, which would break JSON parsing.
THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


class _Message(BaseModel):
    content: str | None = None


class _ChatResponse(BaseModel):
    """The parts of an /api/chat response this provider reads."""

    message: _Message
    prompt_eval_count: int | None = None
    eval_count: int | None = None


class OllamaProvider:
    """Calls a local Ollama server's chat API with structured JSON output."""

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
            base_url: the server root, with or without the OpenAI-compatible /v1 suffix.
            model: the local model that answers every call.
            timeout_seconds: minimum wait per attempt; local inference is slow.
            transport: replaces the network in tests.
        """
        self._url = base_url.rstrip("/").removesuffix(OPENAI_PATH_SUFFIX) + CHAT_PATH
        # Callers name hosted models (from settings rows); the adapter reads this to use and log
        # the local model instead.
        self.model_override = model
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    @logged_llm_call("ollama")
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
        options: dict[str, float] = {
            "num_ctx": CONTEXT_TOKENS,
            "num_predict": MAX_OUTPUT_TOKENS,
            "temperature": DEFAULT_TEMPERATURE,
        }
        # A temperature marks a writing task; without one the answer must be repeatable.
        if temperature is not None:
            options["temperature"] = min(temperature, MAX_WRITING_TEMPERATURE)
            options["repeat_penalty"] = WRITING_REPEAT_PENALTY
        body = {
            "model": self.model_override,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "format": response_schema,
            "options": options,
            "stream": False,
            # Qwen 3 reasons before answering by default. On a machine without a GPU that turns a
            # few seconds into minutes, and every task here only needs the JSON answer.
            "think": False,
        }
        response = self._post(body, max(timeout_seconds, self._timeout_seconds))
        return ProviderResult(
            text=THINK_BLOCK.sub("", response.message.content or "").strip(),
            input_tokens=response.prompt_eval_count,
            output_tokens=response.eval_count,
        )

    def _post(self, body: dict[str, Any], timeout_seconds: float) -> _ChatResponse:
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
            return _ChatResponse.model_validate_json(response.content)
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
