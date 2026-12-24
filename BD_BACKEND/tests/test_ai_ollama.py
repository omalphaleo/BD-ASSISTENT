"""Tests of the local Ollama provider and the AI_PROVIDER switch (D-060).

Needed so a local model can replace Groq without changing what callers receive; every request goes
to an httpx.MockTransport standing in for the Ollama server, so no model is ever called.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from app.ai.adapter import (
    AiInvalidOutputError,
    EmbeddingTask,
    PermanentProviderError,
    PromptRef,
    StructuredResult,
    TransientProviderError,
    build_provider,
    generate_structured,
)
from app.ai.drafting import SYSTEM_PROMPT, RawDraftOutput, parse_sections, system_prompt_for
from app.ai.groq import GroqProvider
from app.ai.ollama import OllamaProvider
from app.ai.validators import SectionSpec, StructureSpec
from app.campaigns import wiring
from app.config import AiProviderName, Settings
from app.content.models import SectionKind

BASE_URL = "http://ollama.test:11434/v1"
Handler = Callable[[httpx.Request], httpx.Response]


class Answer(BaseModel):
    """The smallest schema that shows parsing and validation work."""

    value: int


def _provider(handler: Handler) -> OllamaProvider:
    """A provider whose network is replaced by `handler`."""
    return OllamaProvider(
        base_url=BASE_URL,
        model="qwen3:8b",
        timeout_seconds=120,
        transport=httpx.MockTransport(handler),
    )


def _replying(content: str) -> Handler:
    """A fake server that answers every request with `content` as the model's message."""

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": content},
                "prompt_eval_count": 11,
                "eval_count": 4,
            },
        )

    return handle


def _structured(provider: OllamaProvider) -> StructuredResult[Answer]:
    """Run the adapter's parsing path the way a caller naming a hosted model does."""
    return generate_structured(
        provider=provider,
        task="test",
        prompt=PromptRef(id="test.prompt", version=1),
        model="openai/gpt-oss-120b",
        system_prompt="system",
        user_content="data",
        response_schema={"type": "object"},
        output_model=Answer,
        timeout_seconds=10,
        max_retries=0,
    )


def _generate(provider: OllamaProvider) -> str:
    """One direct provider call, returning the answer text."""
    return provider.generate(
        model="openai/gpt-oss-120b",
        system_prompt="system",
        user_content="data",
        response_schema={"type": "object"},
        timeout_seconds=10,
    ).text


def test_normal_response_and_request_shape() -> None:
    """A reply returns its text and tokens; the request names the local model and long timeout."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _replying('{"value": 7}')(request)

    result = _provider(handle).generate(
        model="openai/gpt-oss-120b",
        system_prompt="system",
        user_content="data",
        response_schema={"type": "object"},
        timeout_seconds=10,
    )

    assert (result.text, result.input_tokens, result.output_tokens) == ('{"value": 7}', 11, 4)
    request = seen[0]
    body: dict[str, Any] = json.loads(request.content)
    assert str(request.url) == "http://ollama.test:11434/api/chat"
    assert request.headers["Authorization"] == "Bearer ollama"
    assert body["model"] == "qwen3:8b"
    assert body["options"] == {"num_ctx": 8192, "num_predict": 2048, "temperature": 0}
    assert body["think"] is False  # thinking is too slow without a GPU
    assert body["format"] == {"type": "object"}
    assert request.extensions["timeout"]["read"] == 120


def test_think_blocks_are_removed_across_lines() -> None:
    """Multi-line <think> blocks are stripped and only the answer text remains."""
    content = '<think>\nfirst {"value": 1}\n</think>\n\n<think>again</think>{"value": 2}'

    assert _generate(_provider(_replying(content))) == '{"value": 2}'


def test_json_is_parsed_after_stripping_and_reports_the_local_model() -> None:
    """A thinking reply validates against the schema and the result names qwen3:8b."""
    result = _structured(_provider(_replying('<think>hmm</think>\n{"value": 3}')))

    assert result.output == Answer(value=3)
    assert result.model == "qwen3:8b"


def test_unclosed_think_block_is_invalid_output() -> None:
    """A cut-off reply with no closing tag is a failure, never text to use."""
    with pytest.raises(AiInvalidOutputError):
        _structured(_provider(_replying('<think>still thinking {"value": 3}')))


def test_writing_calls_cap_temperature_and_penalise_repeats() -> None:
    """A caller asking for 0.7 gets 0.4 with a repeat penalty."""
    seen: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return _replying("{}")(request)

    _provider(handle).generate(
        model="any",
        system_prompt="system",
        user_content="data",
        response_schema={"type": "object"},
        timeout_seconds=10,
        temperature=0.7,
    )

    assert seen[0]["options"]["temperature"] == 0.4
    assert seen[0]["options"]["repeat_penalty"] == 1.05


def _structure(*names: str) -> StructureSpec:
    """A structure holding only the given AI sections."""
    return StructureSpec(
        None, 120, tuple(SectionSpec(n, SectionKind.AI, "", None, False) for n in names)
    )


SEQUENCE = (_structure("subject", "opening"), _structure("body"), _structure("close"))


@pytest.mark.parametrize(
    "first_email",
    [
        {"subject": "Subject: Shopify orders", "opening": "Hello there."},
        {"subject": "", "opening": "Subject: Shopify orders\n\nHello there."},
        {"opening": "Subject: Shopify orders\n\nHello there."},
    ],
)
def test_qwen_reply_with_think_and_subject_label_parses_cleanly(
    first_email: dict[str, str],
) -> None:
    """<think> text and a "Subject:" label are removed, wherever the model put the subject."""
    answer = {
        "first_email": first_email,
        "follow_up_1": {"body": "One."},
        "follow_up_2": {"close": "Two."},
    }
    provider = _provider(_replying(f"<think>\nplan\n</think>\n\n{json.dumps(answer)}"))

    output = RawDraftOutput.model_validate_json(_generate(provider))

    first = parse_sections(SEQUENCE, output)[0]
    assert first == {"subject": "Shopify orders", "opening": "Hello there."}


def test_answer_that_copies_the_example_is_rejected() -> None:
    """An invented name from the local prompt's example never becomes email text."""
    output = RawDraftOutput(
        first_email={"subject": "Zyxorin bookings", "opening": "Hello."},
        follow_up_1={"body": "One."},
        follow_up_2={"close": "Two."},
    )

    with pytest.raises(AiInvalidOutputError):
        parse_sections(SEQUENCE, output)


def test_only_the_local_provider_gets_the_local_prompt() -> None:
    """Ollama is sent the extended prompt under its own ID; Groq's prompt is unchanged."""
    local_text, local_ref = system_prompt_for(_provider(_replying("")))
    hosted_text, hosted_ref = system_prompt_for(GroqProvider(api_key="synthetic-key"))

    assert (hosted_text, hosted_ref.id) == (SYSTEM_PROMPT, "EMAIL_DRAFT_SEQUENCE")
    assert local_text.startswith(SYSTEM_PROMPT)
    assert local_ref.id == "EMAIL_DRAFT_SEQUENCE_LOCAL"


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (429, TransientProviderError),
        (503, TransientProviderError),
        (404, PermanentProviderError),
    ],
)
def test_http_errors_map_to_adapter_errors(status: int, error: type[Exception]) -> None:
    """429 and 5xx are retryable; a model that was never pulled (404) is not."""
    with pytest.raises(error):
        _generate(_provider(lambda _request: httpx.Response(status)))


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout])
def test_server_down_or_slow_is_transient(failure: type[httpx.TransportError]) -> None:
    """Ollama not running, or too slow, raises the retryable error."""

    def handle(request: httpx.Request) -> httpx.Response:
        raise failure("synthetic", request=request)

    with pytest.raises(TransientProviderError):
        _generate(_provider(handle))


def test_unexpected_response_body_is_permanent() -> None:
    """A 200 that is not a chat completion (for example a wrong base URL) is not retried."""
    with pytest.raises(PermanentProviderError):
        _generate(_provider(lambda _request: httpx.Response(200, text="Ollama is running")))


def test_embeddings_are_not_supported() -> None:
    """embed() raises the permanent error so retrieval uses its fallback."""
    with pytest.raises(PermanentProviderError):
        _provider(_replying("")).embed(
            model="any", text="x", task=EmbeddingTask.QUERY, dimension=3, timeout_seconds=1
        )


def _settings(**fields: object) -> Settings:
    """Settings built only from what the test passes (the .env file is not read)."""
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://x:y@localhost/z",
        **fields,
    )


def test_factory_switches_between_groq_and_ollama() -> None:
    """AI_PROVIDER picks the class; Ollama needs no Groq key."""
    groq = build_provider(_settings(ai_provider="groq", groq_api_key="synthetic-key"))
    ollama = build_provider(_settings(ai_provider="ollama", groq_api_key=None))

    assert isinstance(groq, GroqProvider)
    assert isinstance(ollama, OllamaProvider)


@pytest.mark.parametrize("raw", [None, "", "  "])
def test_unset_or_blank_provider_means_groq(
    raw: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No AI_PROVIDER, or an empty .env entry, keeps Groq."""
    if raw is None:
        monkeypatch.delenv("AI_PROVIDER", raising=False)
    else:
        monkeypatch.setenv("AI_PROVIDER", raw)

    assert _settings().ai_provider == AiProviderName.GROQ


def test_development_drafting_uses_ollama_not_the_sample_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With Ollama and no Groq key, development gets the real engine."""
    settings = _settings(ai_provider="ollama", app_env="development", groq_api_key=None)
    monkeypatch.setattr(wiring, "get_settings", lambda: settings)

    assert isinstance(wiring.get_drafting_engine(), wiring.AiDraftingEngine)
