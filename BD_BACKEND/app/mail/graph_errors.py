"""Turns a failed Microsoft answer into a typed GraphError (M7-A3, decisions 4, 5 and 7 of T-497).

Needed so the Graph client, the sender (A4), recovery (A5) and the inbound source (A6) never read
raw HTTP details: they catch the contract's error types and, for two cases the contract does not
name, the two small subclasses defined here. Only the HTTP status, the Retry-After header and
Graph's machine-readable `error.code` are ever used. The error message and body can contain an
address or mail text, so they are never read, stored or logged.
"""

import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Final

from app.mail.connection_contracts import (
    GraphAuthError,
    GraphError,
    GraphPermanentError,
    GraphThrottledError,
    GraphTransientError,
)

__all__ = [
    "MAX_RETRY_AFTER_SECONDS",
    "GraphDeltaResetError",
    "GraphNotFoundError",
    "error_from_response",
    "error_from_token_response",
    "parse_retry_after",
    "safe_error_code",
]

# A server-sent wait above this is treated as this long: a hostile or broken header must not
# park a send for days.
MAX_RETRY_AFTER_SECONDS: Final = 24 * 60 * 60

# Reasons are lowercase letters, digits and underscores (GraphError contract); a Graph code is
# kept only when it already fits, so nothing free-form can reach an error, a log or the database.
_SAFE_CODE: Final = re.compile(r"[a-z0-9_]{1,64}")

# OAuth token-endpoint errors that mean "the user must sign in again" (revoked or expired grant).
_RECONNECT_TOKEN_ERRORS: Final = frozenset(
    {"invalid_grant", "interaction_required", "consent_required", "login_required"}
)


class GraphNotFoundError(GraphPermanentError):
    """HTTP 404: the mailbox or message does not exist (or, for a draft, is already gone).

    A permanent error for every caller that does not know better; recovery (A5) catches it to
    decide between "already sent" and "safe to re-create".
    """

    def __init__(self, reason: str = "not_found") -> None:
        super().__init__(reason)


class GraphDeltaResetError(GraphError):
    """HTTP 410: the stored delta token expired, so the source must resync (A6, FR9).

    Not retryable as such: repeating the same call fails the same way; the caller starts a new
    delta round instead.
    """

    def __init__(self, reason: str = "delta_reset") -> None:
        super().__init__(reason, retryable=False)


def safe_error_code(raw: object) -> str | None:
    """A Graph `error.code` lower-cased, or None if it is missing or not a plain code.

    Args:
        raw: The value found at `error.code` in a JSON error body (any type).
    """
    if not isinstance(raw, str):
        return None
    code = raw.lower()
    return code if _SAFE_CODE.fullmatch(code) else None


def parse_retry_after(value: str | None, now: datetime) -> int | None:
    """Seconds to wait from a Retry-After header (whole seconds or an HTTP date), or None.

    Args:
        value: The raw header value, or None when the header is absent.
        now: The current UTC time from `core.clock.now()`, used for the HTTP-date form so tests
            control it.

    Returns:
        A wait of 0 to MAX_RETRY_AFTER_SECONDS, or None if the header is missing or unreadable.
    """
    if value is None:
        return None
    text = value.strip()
    if text.isascii() and text.isdigit():
        return min(int(text), MAX_RETRY_AFTER_SECONDS)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:  # an HTTP date without a zone is read as UTC
        return None
    return min(max(int((when - now).total_seconds()), 0), MAX_RETRY_AFTER_SECONDS)


def error_from_response(
    status_code: int,
    error_code: str | None,
    retry_after: str | None,
    now: datetime,
) -> GraphError:
    """Classify one non-success Graph answer.

    Mapping (T-497 decision 7): 401 and 403 mean the mailbox's access is refused, so reconnect
    (a 403 caused by a licence problem shows the same hint; it still fails fast); 404 not found;
    410 delta reset; 429 throttled with the parsed wait; 408, 5xx and anything unexpected are
    transient; every other 4xx (bad recipient, conflict, too large) is permanent.

    Args:
        status_code: The HTTP status.
        error_code: Graph's `error.code`, already passed through `safe_error_code`.
        retry_after: The raw Retry-After header, if any.
        now: Current UTC time (`core.clock.now()`), for an HTTP-date Retry-After.

    Returns:
        The error to raise; never raises itself.
    """
    if status_code in (401, 403):
        return GraphAuthError()
    if status_code == 404:
        return GraphNotFoundError()
    if status_code == 410:
        return GraphDeltaResetError()
    if status_code == 429:
        return GraphThrottledError(parse_retry_after(retry_after, now))
    if status_code == 408 or status_code >= 500:
        return GraphTransientError()
    if 400 <= status_code < 500:
        return GraphPermanentError(error_code or "rejected_by_graph")
    # 1xx, 3xx and unexpected 2xx: not something retrying blindly is known to fix, but a bounded
    # retry (four attempts, D-097) is harmless and a later answer may be normal.
    return GraphTransientError("unexpected_status")


def error_from_token_response(
    status_code: int,
    oauth_error: str | None,
    retry_after: str | None,
    now: datetime,
) -> GraphError:
    """Classify a failed answer from the Microsoft token endpoint (refresh-token grant).

    The endpoint reports OAuth errors as a short string (`error`), not Graph's `error.code`. A
    revoked or expired grant means the user must reconnect; a configuration error such as a wrong
    client secret is permanent but is not the user's to fix, so it keeps its own reason.

    Args:
        status_code: The HTTP status.
        oauth_error: The `error` string of the JSON body, already passed through
            `safe_error_code`; None if absent.
        retry_after: The raw Retry-After header, if any.
        now: Current UTC time, for an HTTP-date Retry-After.
    """
    if oauth_error in _RECONNECT_TOKEN_ERRORS:
        return GraphAuthError()
    if status_code in (400, 401, 403):
        return GraphPermanentError(oauth_error or "token_request_rejected")
    return error_from_response(status_code, oauth_error, retry_after, now)
