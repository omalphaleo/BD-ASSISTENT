"""Tests of the email task profiles and the Ollama requests built from them.

Needed so a changed value or payload mapping is noticed: these decide how replies are labelled
and emails are written on a local model. Every request goes to a fake transport.
"""

import json
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from app.ai import classify
from app.ai.adapter import GenerationOptions, GenerationTask
from app.ai.classify_schema import ReplyLabel, build_response_schema
from app.ai.ollama import TASK_PROFILES, OllamaProvider, TaskProfile, build_profile_body
from app.ai.resilience import DraftCallGuard
from app.campaigns.review_schemas import EmailAiAssistRequest
from app.config import Settings

SCHEMA = {"type": "object"}
CLASSIFY = GenerationOptions(GenerationTask.EMAIL_CLASSIFICATION)
COMPOSE = GenerationOptions(GenerationTask.EMAIL_COMPOSITION)


def _settings(**fields: object) -> Settings:
    """Settings built only from what the test passes (the .env file is not read)."""
    return Settings(_env_file=None, database_url="postgresql+psycopg://x:y@localhost/z", **fields)


def _provider(content: str, seen: list[dict[str, Any]], model: str) -> OllamaProvider:
    """A provider whose fake server records each request and answers with `content`."""

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": content}})

    return OllamaProvider(
        base_url="http://ollama.test:11434",
        model=model,
        timeout_seconds=1,
        transport=httpx.MockTransport(handle),
    )


def test_profile_values() -> None:
    """Both profiles hold exactly the agreed values."""
    assert TASK_PROFILES == {
        GenerationTask.EMAIL_CLASSIFICATION: TaskProfile(
            0.05, 0.9, 1.0, 120, "json", False, 4096, 8
        ),
        GenerationTask.EMAIL_COMPOSITION: TaskProfile(0.65, 0.88, 1.08, 500, None, False, 4096, 8),
        GenerationTask.EMAIL_SEQUENCE_DRAFT: TaskProfile(
            0.35, 0.9, 1.0, 900, None, False, 8192, 8
        ),
    }


def test_classification_payload() -> None:
    """think and format are top level; everything else sits in options."""
    body = build_profile_body("local-model", CLASSIFY, "system", "data")

    assert body["model"] == "local-model"
    assert body["think"] is False
    assert body["format"] == "json"
    assert body["options"] == {
        "num_ctx": 4096,
        "num_thread": 8,
        "temperature": 0.05,
        "top_p": 0.9,
        "repeat_penalty": 1.0,
        "num_predict": 120,
    }
    assert body["messages"][1]["content"] == "data"


def test_composition_payload_omits_format_unless_a_schema_is_given() -> None:
    """Plain-text composition has no format key; a caller needing JSON sends its schema."""
    assert "format" not in build_profile_body("m", COMPOSE, "system", "data")
    assert build_profile_body("m", COMPOSE, "system", "data", SCHEMA)["format"] == SCHEMA


@pytest.mark.parametrize(
    ("task", "think"),
    [(GenerationTask.EMAIL_COMPOSITION, True), (GenerationTask.EMAIL_CLASSIFICATION, False)],
)
def test_only_composition_may_think(task: GenerationTask, think: bool) -> None:
    """complex_reply turns thinking on for composition and never for classification."""
    options = GenerationOptions(task, complex_reply=True)

    assert build_profile_body("m", options, "s", "data")["think"] is think


def test_assist_request_accepts_complex_reply() -> None:
    """The flag is optional on the API body and off by default."""
    fields = {"instruction": "Shorter", "target_fields": ["body"]}

    assert EmailAiAssistRequest.model_validate(fields).complex_reply is False
    assert EmailAiAssistRequest.model_validate({**fields, "complex_reply": True}).complex_reply


def test_default_local_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """With OLLAMA_MODEL unset the local model is qwen3.5:9b."""
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)

    assert _settings().ollama_model == "qwen3.5:9b"


@pytest.mark.parametrize(
    ("answer", "category"),
    [
        ('{"category": "interested", "confidence": 0.9}', ReplyLabel.INTERESTED),
        ("Sure, they sound interested.", ReplyLabel.UNCLASSIFIED),
        ('{"category": "interested", "conf', ReplyLabel.UNCLASSIFIED),
    ],
)
def test_classification_uses_its_profile_and_falls_back(
    monkeypatch: pytest.MonkeyPatch, answer: str, category: ReplyLabel
) -> None:
    """The configured model runs the profile; prose or cut-off JSON becomes "unclassified"."""
    # A fresh breaker and no database: only the request and the parsing are under test.
    monkeypatch.setattr(classify, "_classify_guard", DraftCallGuard(max_concurrency=1))
    monkeypatch.setattr(classify, "read_classify_model", lambda _db: "openai/gpt-oss-120b")
    seen: list[dict[str, Any]] = []

    result = classify.classify_reply(
        Session(),
        "Tell me more please.",
        provider=_provider(answer, seen, "another-model:7b"),
        settings=_settings(ai_max_retries=0),
        threshold=Decimal("0.70"),
    )

    assert result.category == category
    assert seen[0]["model"] == "another-model:7b"
    assert seen[0]["options"]["num_predict"] == 120
    assert seen[0]["format"] == build_response_schema()
