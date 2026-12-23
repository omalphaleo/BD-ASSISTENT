"""Tests for the Markdown log of AI requests (T-686).

Needed because a person relies on it to see why an AI call failed; these run the real adapter on
the scripted FakeProvider. Synthetic data only; conftest.py points the log at a temporary
directory.
"""

import pytest
from pydantic import BaseModel

from app.ai.adapter import (
    AiInvalidOutputError,
    AiUnavailableError,
    PromptRef,
    TransientProviderError,
    generate_structured,
)
from app.ai.fake import FakeProvider
from app.core import ai_email_logger
from app.core.ai_request_logger import REQUEST_LOG_NAME, REQUEST_LOG_TITLE


class _Answer(BaseModel):
    """The smallest schema an answer can be checked against."""

    ok: bool


class _RateLimitError(Exception):
    """Stands in for the SDK's 429 error, which carries the status code."""

    status_code = 429


def _call(outcome: object, task: str = "nl_search") -> None:
    """One adapter call with a scripted outcome and no retries."""
    generate_structured(
        provider=FakeProvider([outcome]),  # type: ignore[list-item]
        task=task,
        prompt=PromptRef("TEST", 1),
        model="test-model",
        system_prompt="system",
        user_content="user",
        response_schema={},
        output_model=_Answer,
        timeout_seconds=1,
        max_retries=0,
    )


def _text() -> str:
    """The log file's content."""
    return (ai_email_logger.LOG_DIR / REQUEST_LOG_NAME).read_text("utf-8")


def test_success_logs_type_and_response() -> None:
    """A good answer: request type, status 200, the response and no error."""
    _call({"ok": True})
    text = _text()
    assert text.startswith(REQUEST_LOG_TITLE)
    assert "| **Request Type** | Filter |" in text
    assert "| **Result** | success |" in text
    assert "| **Status Code** | 200 |" in text
    assert "| **Error Type** | - |" in text
    assert '{"ok": true}' in text


def test_provider_error_logs_status_code_type_and_message() -> None:
    """A rate limit: the SDK error's status, class and message are recorded, with no response."""
    error = TransientProviderError("RateLimitError")
    error.__cause__ = _RateLimitError("limit reached")
    with pytest.raises(AiUnavailableError):
        _call(error, task="classify")
    text = _text()
    assert "| **Request Type** | Classification |" in text
    assert "| **Status Code** | 429 |" in text
    assert "| **Error Type** | _RateLimitError |" in text
    assert "| **Error Message** | limit reached |" in text
    assert "_No response._" in text


def test_unusable_answer_logs_the_text_and_both_entries_are_kept() -> None:
    """Bad JSON is recorded as failed with its text, after an earlier entry."""
    _call({"ok": True})
    with pytest.raises(AiInvalidOutputError):
        _call("not json", task="field_assist")
    text = _text()
    assert text.count("## Request — ") == 2
    assert "| **Request Type** | Voice/profile fixing |" in text
    assert "```text\nnot json\n```" in text
