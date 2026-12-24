"""Local Ollama implementation of the AI provider interface (D-060).

Needed so developers can run AI features against a model on their own machine (AI_PROVIDER=ollama);
adapter.build_provider() returns it, and it speaks Ollama's native /api/chat over httpx (the
only API that accepts context size and sampling options), mapping failures onto the adapter's
retryable and permanent error kinds like groq.py does. The per-task tuning (TASK_PROFILES)
lives here because these values only mean something to Ollama.
"""

import re
from dataclasses import dataclass
from typing import Any, Final

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.adapter import (
    EmbeddingTask,
    GenerationOptions,
    GenerationTask,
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


# Qwen's prompt-level switch, for builds that ignore the `think` request field.
NO_THINK_SUFFIX: Final = "/no_think"
APPEND_NO_THINK: Final = False


@dataclass(frozen=True, slots=True)
class TaskProfile:
    """How the local model is run for one kind of task. The model is OLLAMA_MODEL.

    Attributes:
        temperature: sampling temperature.
        top_p: nucleus sampling limit.
        repeat_penalty: 1.0 means no penalty.
        num_predict: most tokens the model may generate, reasoning included.
        response_format: "json", or None for plain text. A caller's JSON schema replaces it.
        think: whether the model reasons before answering.
        num_ctx: context window; Ollama reloads the model when it changes.
        num_thread: CPU threads.
    """

    temperature: float
    top_p: float
    repeat_penalty: float
    num_predict: int
    response_format: str | None
    think: bool = False
    num_ctx: int = 4096
    num_thread: int = 8


# Tuned for a 9B model on a CPU-only machine (i5-13420H, 24 GB RAM).
TASK_PROFILES: Final = {
    GenerationTask.EMAIL_CLASSIFICATION: TaskProfile(
        temperature=0.05,  # agreed range 0.0-0.1
        top_p=0.9,
        repeat_penalty=1.0,
        num_predict=120,  # agreed range 100-150
        response_format="json",
    ),
    GenerationTask.EMAIL_COMPOSITION: TaskProfile(
        temperature=0.65,  # agreed range 0.6-0.7
        top_p=0.88,  # agreed range 0.85-0.9
        repeat_penalty=1.08,  # agreed range 1.05-1.1
        num_predict=500,  # agreed range 400-600
        response_format=None,
    ),
    # The three-email draft (T-697): steadier than single-email writing and with room for JSON.
    GenerationTask.EMAIL_SEQUENCE_DRAFT: TaskProfile(
        temperature=0.35,
        top_p=0.9,
        repeat_penalty=1.0,  # penalties distort JSON and copied names
        num_predict=900,
        response_format=None,  # the caller always sends a JSON schema
        num_ctx=8192,
    ),
}


class _Message(BaseModel):
    content: str | None = None


class _ChatResponse(BaseModel):
    """The parts of an /api/chat response this provider reads."""

    message: _Message
    prompt_eval_count: int | None = None
    eval_count: int | None = None


def _messages(system_prompt: str, user_content: str) -> list[dict[str, str]]:
    """The two-message chat every call sends."""
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


def build_profile_body(
    model: str,
    options: GenerationOptions,
    system_prompt: str,
    user_content: str,
    response_schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The /api/chat request for a task that has a profile.

    `think` and `format` go at the top level, the sampling and size settings in `options`.

    Args:
        model: the local model.
        options: the task, and whether this request may think.
        system_prompt: fixed instructions.
        user_content: the allow-listed payload.
        response_schema: JSON schema the answer must follow. It replaces the profile's format,
            because drafting reads JSON sections even though composition has no format of its own.

    Returns:
        The request body; `format` is left out when neither the caller nor the profile sets one.
    """
    profile = TASK_PROFILES[options.task]
    # Only composition may be asked to think; classification is always a direct answer.
    think = profile.think or (
        options.complex_reply and options.task == GenerationTask.EMAIL_COMPOSITION
    )
    if APPEND_NO_THINK and not think:
        user_content = f"{user_content}\n{NO_THINK_SUFFIX}"
    body: dict[str, Any] = {
        "model": model,
        "messages": _messages(system_prompt, user_content),
        "options": {
            "num_ctx": profile.num_ctx,
            "num_thread": profile.num_thread,
            "temperature": profile.temperature,
            "top_p": profile.top_p,
            "repeat_penalty": profile.repeat_penalty,
            "num_predict": profile.num_predict,
        },
        "stream": False,
        "think": think,
    }
    response_format = response_schema or profile.response_format
    if response_format:
        body["format"] = response_format
    return body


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
        options: GenerationOptions | None = None,
    ) -> ProviderResult:
        """Ask the local model for JSON matching `response_schema` and return the answer text.

        `model` is replaced by the configured local model, and <think> blocks are removed.
        With `options`, the task's profile decides every parameter and `temperature` is not
        used.

        Raises:
            TransientProviderError: timeout, connection error, HTTP 408, 429 or 5xx.
            PermanentProviderError: any other HTTP error (for example a model that was never
                pulled), an unusable address or a response of an unexpected shape.
        """
        if options is None:
            body = self._default_body(system_prompt, user_content, response_schema, temperature)
        else:
            body = build_profile_body(
                self.model_override, options, system_prompt, user_content, response_schema
            )
        response = self._post(body, max(timeout_seconds, self._timeout_seconds))
        return ProviderResult(
            text=THINK_BLOCK.sub("", response.message.content or "").strip(),
            input_tokens=response.prompt_eval_count,
            output_tokens=response.eval_count,
        )

    def _default_body(
        self,
        system_prompt: str,
        user_content: str,
        response_schema: dict[str, Any],
        temperature: float | None,
    ) -> dict[str, Any]:
        """The request for every task without a profile (search, knowledge, field help)."""
        options: dict[str, float] = {
            "num_ctx": CONTEXT_TOKENS,
            "num_predict": MAX_OUTPUT_TOKENS,
            "temperature": DEFAULT_TEMPERATURE,
        }
        # A temperature marks a writing task; without one the answer must be repeatable.
        if temperature is not None:
            options["temperature"] = min(temperature, MAX_WRITING_TEMPERATURE)
            options["repeat_penalty"] = WRITING_REPEAT_PENALTY
        return {
            "model": self.model_override,
            "messages": _messages(system_prompt, user_content),
            "format": response_schema,
            "options": options,
            "stream": False,
            # Qwen 3 reasons before answering by default. On a machine without a GPU that turns a
            # few seconds into minutes, and every task here only needs the JSON answer.
            "think": False,
        }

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
