"""Tests for mail/oauth.py: the Microsoft authorization-code flow with PKCE (M7-A2).

Needed to prove the sign-in URL asks for exactly the four scopes with an S256 challenge and the
exact redirect URI, that the code exchange and `/me` read produce a verified lower-case address,
that every Microsoft failure becomes a stable OAuthFlowError, and that no secret is ever logged
or shown. Microsoft is replaced by httpx.MockTransport answering with synthetic JSON files in
tests/fixtures/graph/a2_*.json; nothing here touches the network or the database.
"""

import json
import logging
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.mail import oauth
from app.mail.connection_contracts import GRAPH_SCOPES
from app.mail.oauth import (
    build_authorize_url,
    check_callback_error,
    complete_sign_in,
)
from app.mail.oauth_state import OAuthFlowError

FIXTURES = Path(__file__).parent / "fixtures" / "graph"
CLIENT_SECRET = "synthetic-client-secret"
CODE = "synthetic-auth-code"
VERIFIER = "synthetic-code-verifier-0123456789-0123456789-0123456789"
REDIRECT = "https://bd.example.com/mailbox-connections/callback"

Handler = Callable[[httpx.Request], httpx.Response]


def fixture(name: str, status: int = 200) -> httpx.Response:
    """A mock Microsoft answer built from a synthetic JSON fixture file."""
    return httpx.Response(status, json=json.loads((FIXTURES / name).read_text(encoding="utf-8")))


@pytest.fixture(autouse=True)
def microsoft_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for the MS_* environment: a configured single-tenant confidential client."""
    settings = Settings.model_construct(
        ms_client_id="synthetic-client-id",
        ms_client_secret=SecretStr(CLIENT_SECRET),
        ms_tenant_id="synthetic-tenant",
        ms_redirect_uri=REDIRECT,
    )
    monkeypatch.setattr(oauth, "get_settings", lambda: settings)


def sign_in(
    token: Callable[[], httpx.Response], me: Callable[[], httpx.Response] | None = None
) -> tuple[oauth.VerifiedMailbox | None, list[httpx.Request]]:
    """Run complete_sign_in against a mock Microsoft; return the result and every request seen."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/token"):
            return token()
        assert me is not None, "the /me call must not happen after a failed token exchange"
        return me()

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return complete_sign_in(CODE, VERIFIER, client=client), seen


def reason_of(
    token: Callable[[], httpx.Response], me: Callable[[], httpx.Response] | None = None
) -> OAuthFlowError:
    """The OAuthFlowError a sign-in raises (fails the test if it succeeds)."""
    with pytest.raises(OAuthFlowError) as raised:
        sign_in(token, me)
    return raised.value


def test_authorize_url_requests_the_four_scopes_with_s256_and_the_exact_redirect() -> None:
    """The URL has the tenant, client id, only the four scopes, S256, state, redirect, prompt."""
    url = urlsplit(build_authorize_url("the-state", "the-challenge"))
    query = {key: values[0] for key, values in parse_qs(url.query).items()}
    assert url.netloc == "login.microsoftonline.com"
    assert url.path == "/synthetic-tenant/oauth2/v2.0/authorize"
    assert query["scope"].split() == list(GRAPH_SCOPES)
    assert query["code_challenge"] == "the-challenge"
    assert query["code_challenge_method"] == "S256"
    assert query["state"] == "the-state"
    assert query["redirect_uri"] == REDIRECT
    assert query["response_type"] == "code"
    assert query["client_id"] == "synthetic-client-id"
    assert query["prompt"] == "select_account"  # T-485 decision 8


def test_authorize_url_never_contains_the_client_secret_or_a_verifier() -> None:
    """Only the public challenge may travel in the browser URL."""
    url = build_authorize_url("s", "c")
    assert CLIENT_SECRET not in url and "code_verifier" not in url


def test_callback_error_becomes_consent_denied() -> None:
    """Microsoft's `error=access_denied` on the callback raises consent_denied."""
    with pytest.raises(OAuthFlowError) as raised:
        check_callback_error("access_denied")
    assert raised.value.reason == "consent_denied"


def test_callback_without_an_error_passes() -> None:
    """No error parameter (None or empty) means the callback may continue."""
    check_callback_error(None)
    check_callback_error("")


def test_successful_sign_in_returns_the_verified_lowercase_address() -> None:
    """Happy path: address lower-cased, account id, refresh token and granted scope returned."""
    result, _ = sign_in(lambda: fixture("a2_token_ok.json"), lambda: fixture("a2_me_ok.json"))
    assert result is not None
    assert result.address == "rep.synthetic@example.com"
    assert result.microsoft_account_id == "00000000-0000-0000-0000-00000000a2a2"
    assert result.refresh_token == "synthetic-refresh-token"
    assert "Mail.Send" in result.scope  # stored as Microsoft returned it


def test_token_request_carries_the_code_verifier_secret_and_redirect() -> None:
    """The exchange sends the PKCE verifier, the client secret and the exact redirect URI."""
    _, seen = sign_in(lambda: fixture("a2_token_ok.json"), lambda: fixture("a2_me_ok.json"))
    token_request = seen[0]
    assert token_request.url.host == "login.microsoftonline.com"
    form = parse_qs(token_request.content.decode())
    assert form["grant_type"] == ["authorization_code"]
    assert form["code"] == [CODE]
    assert form["code_verifier"] == [VERIFIER]
    assert form["client_secret"] == [CLIENT_SECRET]
    assert form["redirect_uri"] == [REDIRECT]


def test_me_call_uses_the_access_token_and_asks_only_for_id_and_mail() -> None:
    """`/me` is called once with a bearer token and `$select=id,mail`."""
    _, seen = sign_in(lambda: fixture("a2_token_ok.json"), lambda: fixture("a2_me_ok.json"))
    me_request = seen[1]
    assert me_request.url.host == "graph.microsoft.com"
    assert me_request.headers["Authorization"] == "Bearer synthetic-access-token"
    assert me_request.url.params["$select"] == "id,mail"
    assert len(seen) == 2


def test_scope_names_are_matched_without_the_graph_prefix_and_ignoring_case() -> None:
    """Short or mixed-case scope names count; extra scopes such as openid are accepted."""
    body = {
        "access_token": "a",
        "refresh_token": "r",
        "scope": "mail.send MAIL.READWRITE User.Read openid profile email something.else",
    }
    result, _ = sign_in(lambda: httpx.Response(200, json=body), lambda: fixture("a2_me_ok.json"))
    assert result is not None


def test_rejected_code_is_code_rejected_and_not_retryable() -> None:
    """invalid_grant (HTTP 400) raises code_rejected; the /me call is never made."""
    error = reason_of(lambda: fixture("a2_token_invalid_grant.json", 400))
    assert (error.reason, error.retryable) == ("code_rejected", False)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_throttling_and_server_errors_are_retryable_unavailable(status: int) -> None:
    """HTTP 429 and 5xx from the token endpoint raise microsoft_unavailable (retryable)."""
    error = reason_of(lambda: httpx.Response(status, json={"error": "x"}))
    assert (error.reason, error.retryable) == ("microsoft_unavailable", True)


@pytest.mark.parametrize(
    "failure", [httpx.ConnectTimeout("slow"), httpx.ReadTimeout("slow"), httpx.ConnectError("down")]
)
def test_timeouts_and_network_faults_are_retryable_unavailable(failure: httpx.HTTPError) -> None:
    """A timeout or connection error raises microsoft_unavailable and hides the original error."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise failure

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(OAuthFlowError) as raised:
            complete_sign_in(CODE, VERIFIER, client=client)
    assert (raised.value.reason, raised.value.retryable) == ("microsoft_unavailable", True)
    assert raised.value.__cause__ is None  # `from None`: no request URL leaks through


def test_missing_required_scope_is_scope_mismatch() -> None:
    """The user unticked Mail.ReadWrite: nothing is returned and the error is scope_mismatch."""
    error = reason_of(lambda: fixture("a2_token_missing_scope.json"))
    assert error.reason == "scope_mismatch"


def test_missing_refresh_token_is_scope_mismatch() -> None:
    """No refresh token means offline_access was not granted: scope_mismatch."""
    error = reason_of(lambda: fixture("a2_token_no_refresh.json"))
    assert error.reason == "scope_mismatch"


def test_account_without_a_mail_address_is_no_mailbox() -> None:
    """`/me` with `mail: null` raises no_mailbox (T-482 decision 5)."""
    error = reason_of(lambda: fixture("a2_token_ok.json"), lambda: fixture("a2_me_no_mail.json"))
    assert error.reason == "no_mailbox"


def test_me_refusal_is_code_rejected_and_me_outage_is_unavailable() -> None:
    """`/me` answering 401 is code_rejected; answering 500 is retryable microsoft_unavailable."""
    refused = reason_of(lambda: fixture("a2_token_ok.json"), lambda: httpx.Response(401, json={}))
    outage = reason_of(lambda: fixture("a2_token_ok.json"), lambda: httpx.Response(500, json={}))
    assert refused.reason == "code_rejected"
    assert (outage.reason, outage.retryable) == ("microsoft_unavailable", True)


def test_a_non_json_answer_is_code_rejected() -> None:
    """A garbled token response does not crash: it raises code_rejected."""
    error = reason_of(lambda: httpx.Response(200, text="<html>not json</html>"))
    assert error.reason == "code_rejected"


def test_missing_microsoft_settings_fail_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Called without MS_* settings (mock mode): RuntimeError, not a request to Microsoft."""
    empty = Settings.model_construct()
    monkeypatch.setattr(oauth, "get_settings", lambda: empty)
    with pytest.raises(RuntimeError, match="MAIL_PROVIDER=graph"):
        build_authorize_url("s", "c")


def test_no_secret_appears_in_logs_errors_or_repr(caplog: pytest.LogCaptureFixture) -> None:
    """Refresh token, access token, code, verifier and client secret stay out of every output."""
    secrets_seen = ["synthetic-refresh-token", "synthetic-access-token", CODE, VERIFIER]
    with caplog.at_level(logging.DEBUG):
        result, _ = sign_in(lambda: fixture("a2_token_ok.json"), lambda: fixture("a2_me_ok.json"))
        error = reason_of(lambda: fixture("a2_token_invalid_grant.json", 400))
    assert result is not None
    shown = repr(result) + repr(error) + str(error) + caplog.text
    for secret in [*secrets_seen, CLIENT_SECRET]:
        assert secret not in shown
