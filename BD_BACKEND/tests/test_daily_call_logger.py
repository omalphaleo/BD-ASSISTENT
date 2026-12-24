"""Tests for the daily call log (T-687).

Needed because the file must stay a valid table, never hold a secret and never break a call.
Synthetic data only; conftest.py points the log at a temporary directory.
"""

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai.adapter import TransientProviderError
from app.ai.call_logging import logged_llm_call
from app.ai.fake import FakeProvider
from app.core import ai_email_logger
from app.core.daily_call_logger import CALL_LOG_HEADER, REDACTED, log_call
from app.core.request_log_middleware import log_requests
from app.mail.graph_client import log_graph_call


def _text() -> str:
    """The one daily file's content; fails if there is not exactly one."""
    (path,) = ai_email_logger.LOG_DIR.glob("api_calls/api_calls_????-??-??.md")
    return path.read_text("utf-8")


def test_rows_join_the_header_and_are_appended() -> None:
    """Two calls: one header, two rows directly under the table's separator."""
    log_call(call_type="HTTP_API", action="GET /a", status_code=200, latency_ms=12.4)
    log_call(call_type="DB_JOB", action="job")
    text = _text()
    assert text.count(CALL_LOG_HEADER) == 1
    rows = text.split(CALL_LOG_HEADER + "\n")[1].splitlines()
    assert len(rows) == 2
    assert "| HTTP_API | GET /a | system | SUCCESS (200) | 12 ms | - | - |" in rows[0]
    assert "| DB_JOB | job |" in rows[1]


def test_secrets_pipes_and_newlines_are_made_safe() -> None:
    """Sensitive keys and inline secrets are hidden; the row stays one line."""
    log_call(
        call_type="LLM_CALL",
        action="generate",
        notes="a|b\nsecond token=abc123 Authorization: Bearer abcdefghij",
        metadata={"password": "hunter2", "nested": {"Refresh_Token": "zzz"}, "safe": "kept"},
    )
    text = _text()
    for secret in ("hunter2", "zzz", "abc123", "abcdefghij"):
        assert secret not in text
    assert REDACTED in text
    assert "a\\|b<br>second" in text
    assert "kept" in text


def test_request_is_logged_with_route_template_and_shares_its_id() -> None:
    """The URL's ID and query stay out, and a call made inside carries the request's ID."""
    app = FastAPI()
    app.middleware("http")(log_requests)

    @app.get("/things/{thing_id}")
    def thing(thing_id: str) -> None:
        log_call(call_type="LLM_CALL", action="inside")

    TestClient(app).get("/things/secret-value?token=abc")
    text = _text()
    assert "GET /things/{thing_id}" in text
    assert "secret-value" not in text
    inner, outer = text.split(CALL_LOG_HEADER + "\n")[1].splitlines()
    assert inner.split(" | ")[1] == outer.split(" | ")[1]


def test_llm_wrapper_logs_tokens_and_errors() -> None:
    """A successful call records tokens; a failing one is recorded and re-raised."""

    class Provider(FakeProvider):
        generate = logged_llm_call("groq")(FakeProvider.generate)

    provider = Provider([{"ok": True}, TransientProviderError("RateLimitError")])
    arguments = {
        "model": "m",
        "system_prompt": "s",
        "user_content": "u",
        "response_schema": {},
        "timeout_seconds": 1.0,
    }
    provider.generate(**arguments)  # type: ignore[arg-type]
    with pytest.raises(TransientProviderError):
        provider.generate(**arguments)  # type: ignore[arg-type]
    text = _text()
    assert "| groq/m | tokens in 10 / out 5 |" in text
    assert "TransientProviderError: RateLimitError" in text


def test_graph_row_has_no_ids_query_or_body() -> None:
    """A failed Graph call: path without IDs or query, status and Graph's error code only."""
    request = httpx.Request(
        "POST", f"https://graph.example/v1.0/me/messages/A1{'x' * 40}/send?q=private"
    )
    response = httpx.Response(
        403, json={"error": {"code": "ErrorAccessDenied", "message": "mail text"}}
    )
    log_graph_call(request, 0.0, response)
    text = _text()
    assert "POST /v1.0/me/messages/{id}/send" in text
    assert "ERROR (403)" in text
    assert "erroraccessdenied" in text
    assert "private" not in text and "mail text" not in text
