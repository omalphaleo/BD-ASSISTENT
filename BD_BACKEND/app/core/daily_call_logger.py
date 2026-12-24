"""Daily Markdown table of outside calls: HTTP API, LLM and Microsoft Graph (T-687).

Needed so a person can follow one day's traffic and spot failures in a single file; the request
middleware, the AI providers and the Graph clients call log_call(). One file per day (IST), in
logs/api_calls/.
"""

import json
import re
import uuid
from contextvars import ContextVar
from datetime import timedelta, timezone
from typing import Any

from app.core.ai_email_logger import _cell, append_entry
from app.core.clock import now

# India Standard Time has no daylight saving, so a fixed offset needs no time zone database.
IST = timezone(timedelta(hours=5, minutes=30))
CALL_LOG_HEADER = (
    "| Time | Req ID | Type | Action / Endpoint | User | Status | Latency | Provider / Model "
    "| Notes / Error |\n"
    "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"
)
REDACTED = "***REDACTED***"
SENSITIVE_KEYS = frozenset(
    {"password", "token", "access_token", "refresh_token", "authorization", "api_key",
     "client_secret"}
)
# Inside LOG_DIR, apart from the other logs.
CALL_LOG_FOLDER = "api_calls"
MAX_NOTES_CHARS = 300
REQUEST_ID_CHARS = 8

# "password=abc", "token: abc", '"api_key": "abc"' and "Bearer abc" inside free text.
_SECRET_IN_TEXT = re.compile(
    r"""(?i)\b((?:access_|refresh_)?token|password|authorization|api_key|client_secret)"""
    r"""(["']?\s*[=:]\s*["']?)(?:bearer\s+)?[^\s"',&}]+"""
)
_BEARER = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}")

# Set by the request middleware so LLM and Graph rows made during a request share its ID.
current_request_id: ContextVar[str | None] = ContextVar("current_request_id", default=None)


def new_request_id() -> str:
    """A short random ID that ties the rows of one request together."""
    return uuid.uuid4().hex[:REQUEST_ID_CHARS]


def _redact_text(text: str) -> str:
    """Hide secrets written inside free text."""
    text = _SECRET_IN_TEXT.sub(lambda match: f"{match[1]}{match[2]}{REDACTED}", text)
    return _BEARER.sub(lambda match: match[1] + REDACTED, text)


def _redact(value: Any) -> Any:
    """Copy metadata with every sensitive key's value hidden, at any depth."""
    if isinstance(value, dict):
        return {
            key: REDACTED
            if str(key).lower().replace("-", "_") in SENSITIVE_KEYS
            else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_redact(item) for item in value]
    return _redact_text(value) if isinstance(value, str) else value


def log_call(
    *,
    call_type: str,
    action: str,
    status: str = "SUCCESS",
    status_code: int | None = None,
    latency_ms: float | None = None,
    user: str = "system",
    provider: str | None = None,
    tokens: str | None = None,
    notes: str | None = None,
    metadata: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> None:
    """Append one row to logs/api_calls/api_calls_YYYY-MM-DD.md; a write failure only warns.

    Args:
        call_type: HTTP_API, LLM_CALL, MS_GRAPH or DB_JOB.
        action: What was called, for example "GET /campaigns". Never a URL with a query.
        status: SUCCESS or ERROR.
        status_code: HTTP status, when there is one.
        latency_ms: How long the call took.
        user: Who caused it: a user ID, "anonymous" or "system".
        provider: Provider and model of an LLM call.
        tokens: Token usage of an LLM call.
        notes: Short note or error summary; never mail bodies.
        metadata: Extra facts; sensitive keys are hidden.
        request_id: Defaults to the current request's ID, else a new one.
    """
    moment = now().astimezone(IST)
    details = [notes, f"tokens {tokens}" if tokens else None]
    if metadata:
        details.append(json.dumps(_redact(metadata), default=str))
    text = _redact_text("; ".join(part for part in details if part))
    if len(text) > MAX_NOTES_CHARS:
        text = f"{text[:MAX_NOTES_CHARS]}..."
    cells = (
        moment.strftime("%H:%M:%S"),
        request_id or current_request_id.get() or new_request_id(),
        call_type,
        _redact_text(action),
        user,
        status if status_code is None else f"{status} ({status_code})",
        "-" if latency_ms is None else f"{latency_ms:.0f} ms",
        provider or "-",
        text or "-",
    )
    day = moment.strftime("%Y-%m-%d")
    append_entry(
        f"{CALL_LOG_FOLDER}/api_calls_{day}.md",
        f"# API Calls — {day} (IST)\n\n{CALL_LOG_HEADER}",
        f"| {' | '.join(_cell(cell) for cell in cells)} |\n",
        gap="\n",
    )
