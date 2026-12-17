"""Tests for mail/graph_errors.py: how a failed Microsoft answer becomes a typed GraphError (M7-A3).

Needed because the send retry policy (D-097), crash recovery and the delta source all branch on
these types; a wrong mapping would retry a permanent failure or give up on a transient one.
Pure functions: no network, no database, no clock except the `now` value each test passes in.
"""

from datetime import UTC, datetime

import pytest

from app.mail.connection_contracts import (
    GraphAuthError,
    GraphError,
    GraphPermanentError,
    GraphThrottledError,
    GraphTransientError,
)
from app.mail.graph_errors import (
    MAX_RETRY_AFTER_SECONDS,
    GraphDeltaResetError,
    GraphNotFoundError,
    error_from_response,
    error_from_token_response,
    parse_retry_after,
    safe_error_code,
)

NOW = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("status", "expected", "retryable"),
    [
        (401, GraphAuthError, False),
        (403, GraphAuthError, False),
        (404, GraphNotFoundError, False),
        (410, GraphDeltaResetError, False),
        (429, GraphThrottledError, True),
        (408, GraphTransientError, True),
        (500, GraphTransientError, True),
        (503, GraphTransientError, True),
        (400, GraphPermanentError, False),
        (409, GraphPermanentError, False),
        (413, GraphPermanentError, False),
        (302, GraphTransientError, True),
    ],
)
def test_status_maps_to_the_expected_error_type(
    status: int, expected: type[GraphError], retryable: bool
) -> None:
    """Each HTTP status maps to its documented error type and retry flag (decision 7)."""
    error = error_from_response(status, None, None, NOW)
    assert type(error) is expected
    assert error.retryable is retryable


def test_auth_errors_all_ask_the_owner_to_reconnect() -> None:
    """401 and 403 both carry the reason `reconnect_needed` (decision 5)."""
    assert error_from_response(401, None, None, NOW).reason == "reconnect_needed"
    assert error_from_response(403, "erroraccessdenied", None, NOW).reason == "reconnect_needed"


def test_not_found_and_delta_reset_are_graph_errors_callers_can_catch_as_base() -> None:
    """The two local subclasses are GraphError, so a handler for the contract base catches them."""
    assert isinstance(GraphNotFoundError(), GraphPermanentError)
    assert isinstance(GraphDeltaResetError(), GraphError)


def test_permanent_4xx_keeps_a_safe_graph_code_as_its_reason() -> None:
    """A bad-recipient 400 keeps Graph's code (lower-case) so the failure is explainable."""
    assert error_from_response(400, "errorinvalidrecipients", None, NOW).reason == (
        "errorinvalidrecipients"
    )
    assert error_from_response(400, None, None, NOW).reason == "rejected_by_graph"


def test_throttled_carries_the_parsed_wait() -> None:
    """429 with Retry-After: 30 exposes 30 seconds; without the header the wait is None."""
    with_header = error_from_response(429, None, "30", NOW)
    assert isinstance(with_header, GraphThrottledError)
    assert with_header.retry_after_seconds == 30
    without = error_from_response(429, None, None, NOW)
    assert isinstance(without, GraphThrottledError)
    assert without.retry_after_seconds is None


def test_retry_after_in_seconds_and_as_an_http_date() -> None:
    """Both header forms parse; the date form is measured from the injected `now`."""
    assert parse_retry_after("120", NOW) == 120
    assert parse_retry_after(" 5 ", NOW) == 5
    assert parse_retry_after("Tue, 15 Dec 2026 10:01:30 GMT", NOW) == 90


def test_retry_after_in_the_past_is_zero_and_huge_values_are_capped() -> None:
    """A date already passed waits 0; an absurd value is capped at 24 hours."""
    assert parse_retry_after("Tue, 15 Dec 2026 09:00:00 GMT", NOW) == 0
    assert parse_retry_after("99999999", NOW) == MAX_RETRY_AFTER_SECONDS


@pytest.mark.parametrize("value", [None, "", "soon", "-5", "12.5", "Tue, 15 Dec 2026 10:01:30"])
def test_unreadable_retry_after_is_none(value: str | None) -> None:
    """A missing, empty, negative, fractional or zone-less value gives None, never an exception."""
    assert parse_retry_after(value, NOW) is None


def test_safe_error_code_lowercases_plain_codes_and_drops_anything_else() -> None:
    """Only a plain code survives; free text, punctuation, non-strings and long ones are dropped."""
    assert safe_error_code("ErrorItemNotFound") == "erroritemnotfound"
    assert safe_error_code("Weird Code!") is None
    assert safe_error_code("a@b.com") is None
    assert safe_error_code("x" * 65) is None
    assert safe_error_code(None) is None
    assert safe_error_code(42) is None


def test_token_endpoint_errors_that_mean_reconnect() -> None:
    """invalid_grant (and similar) on the token endpoint ask the user to reconnect."""
    for code in ("invalid_grant", "interaction_required", "consent_required"):
        assert type(error_from_token_response(400, code, None, NOW)) is GraphAuthError


def test_token_endpoint_configuration_error_is_permanent_with_its_own_reason() -> None:
    """A wrong client secret is permanent but not blamed on the user (reason keeps the code)."""
    error = error_from_token_response(401, "invalid_client", None, NOW)
    assert type(error) is GraphPermanentError
    assert error.reason == "invalid_client"


def test_token_endpoint_throttle_and_server_errors_are_retryable() -> None:
    """429 and 5xx from the token endpoint follow the same retryable mapping as Graph."""
    assert type(error_from_token_response(429, None, "7", NOW)) is GraphThrottledError
    assert type(error_from_token_response(503, None, None, NOW)) is GraphTransientError
