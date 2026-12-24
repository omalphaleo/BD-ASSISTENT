"""Microsoft OAuth 2.0 authorization-code flow with PKCE for connecting a mailbox (M7-A2).

Needed so a Rep or Admin can prove they own an Outlook mailbox and grant the app limited access
(plan 13). The connect service (M7-A7) builds the sign-in URL here, then hands the callback's
code to complete_sign_in(), which returns the verified address and the refresh token to store
through `token_store`. This is one of only two files allowed to import an HTTP client (the other
is the Graph client); the only calls are Microsoft's token endpoint and Graph `/me`. Their
addresses come from `graph_client.authority_url()` and `graph_base_url()` (the real Microsoft
unless the test-only overrides of the M7-B9 browser journey are set).
No code, token, secret or response body is ever logged or put in an error message; the daily
call log gets only method, path, status and duration.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Final

import httpx

from app.config import Settings, get_settings
from app.mail.connection_contracts import GRAPH_SCOPES
from app.mail.graph_client import authority_url, graph_base_url, log_graph_call
from app.mail.oauth_state import OAuthFlowError

__all__ = [
    "HTTP_TIMEOUT_SECONDS",
    "REQUIRED_GRANTED_SCOPES",
    "VerifiedMailbox",
    "build_authorize_url",
    "check_callback_error",
    "complete_sign_in",
]

# Applies to both Microsoft calls (T-487 default): a sign-in is interactive, so fail fast.
HTTP_TIMEOUT_SECONDS: Final = 10.0

_GRAPH_SCOPE_PREFIX: Final = "https://graph.microsoft.com/"

# Scopes that must appear in the granted list (T-484 decision 6). offline_access is not listed
# because Microsoft may omit it from the text; a returned refresh token is its proof.
REQUIRED_GRANTED_SCOPES: Final = frozenset({"mail.send", "mail.readwrite", "user.read"})


@dataclass(frozen=True)
class VerifiedMailbox:
    """The result of a successful sign-in, ready for the connect service to store.

    Attributes:
        address: The mailbox's primary SMTP address, lower-case (`/me` `mail`).
        microsoft_account_id: Microsoft's stable object id for the account (`/me` `id`).
        refresh_token: The plain refresh token; the caller stores it only through `token_store`.
        scope: The scopes Microsoft granted, space separated, as returned.
    """

    address: str
    microsoft_account_id: str
    # repr=False: a printed or logged result must never show the token.
    refresh_token: str = field(repr=False)
    scope: str


def _microsoft_settings() -> tuple[Settings, str, str, str]:
    """The settings the flow needs, narrowed to non-empty values.

    Raises:
        RuntimeError: If the Microsoft settings are missing, which config.py only allows while
            MAIL_PROVIDER is `mock`; the connect flow must not run in that mode.
    """
    settings = get_settings()
    if (
        not settings.ms_client_id
        or not settings.ms_tenant_id
        or not settings.ms_redirect_uri
        or settings.ms_client_secret is None
    ):
        raise RuntimeError("The Microsoft connect flow needs MAIL_PROVIDER=graph and MS_* settings")
    return settings, settings.ms_client_id, settings.ms_tenant_id, settings.ms_redirect_uri


def build_authorize_url(state: str, code_challenge: str) -> str:
    """The Microsoft sign-in URL for one pending sign-in.

    Requests only the four scopes of the contract, forces the account picker (T-485 decision 8)
    so a Rep already signed in as another account does not connect it by accident, and uses the
    exact redirect URI registered in Azure.

    Raises:
        RuntimeError: If the Microsoft settings are missing (see _microsoft_settings).
    """
    _, client_id, tenant_id, redirect_uri = _microsoft_settings()
    # httpx.URL encodes the query, so no urllib import is needed (the network guard forbids it).
    url = httpx.URL(
        f"{authority_url()}/{tenant_id}/oauth2/v2.0/authorize",
        params={
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "response_mode": "query",
            "scope": " ".join(GRAPH_SCOPES),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        },
    )
    return str(url)


def check_callback_error(error: str | None) -> None:
    """Turn an `error` query parameter on the callback into a flow error.

    Microsoft redirects back with `error=access_denied` (and others) when the user declines or
    the sign-in fails. The raw error text is not kept; the reason alone is enough for the UI.

    Raises:
        OAuthFlowError: `consent_denied` if an error is present.
    """
    if error:
        raise OAuthFlowError("consent_denied")


@contextmanager
def _http(client: httpx.Client | None) -> Iterator[httpx.Client]:
    """Yield the given client, or a short-lived one with the standard timeout (closed after)."""
    if client is not None:
        yield client
        return
    with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as own_client:
        yield own_client


def _send(request: httpx.Request, http: httpx.Client) -> httpx.Response:
    """Send one request and classify every failure into an OAuthFlowError.

    Raises:
        OAuthFlowError: `microsoft_unavailable` (retryable) for a timeout, network fault, 429 or
            5xx; `code_rejected` for any other non-200 answer.
    """
    started = time.perf_counter()
    try:
        response = http.send(request)
    except httpx.HTTPError:
        log_graph_call(request, started, None)
        # `from None`: the original error can carry the request URL and adds nothing useful.
        raise OAuthFlowError("microsoft_unavailable", retryable=True) from None
    log_graph_call(request, started, response)
    if response.status_code == 429 or response.status_code >= 500:
        raise OAuthFlowError("microsoft_unavailable", retryable=True)
    if response.status_code != 200:
        raise OAuthFlowError("code_rejected")
    return response


def _json_object(response: httpx.Response) -> dict[str, object]:
    """The response body as a JSON object, or a `code_rejected` error if it is anything else."""
    try:
        body = response.json()
    except ValueError:
        raise OAuthFlowError("code_rejected") from None
    if not isinstance(body, dict):
        raise OAuthFlowError("code_rejected")
    return body


def _scope_names(scope: str) -> set[str]:
    """Granted scope names, lower-case with Microsoft's optional Graph prefix removed."""
    names = set()
    for item in scope.split():
        lowered = item.lower()
        names.add(lowered.removeprefix(_GRAPH_SCOPE_PREFIX.lower()))
    return names


def _exchange_code(http: httpx.Client, code: str, code_verifier: str) -> tuple[str, str, str]:
    """Swap the authorization code for tokens.

    Returns:
        The access token, the refresh token and the granted scope string.

    Raises:
        OAuthFlowError: `microsoft_unavailable`, `code_rejected` or `scope_mismatch`.
    """
    settings, client_id, tenant_id, redirect_uri = _microsoft_settings()
    assert settings.ms_client_secret is not None  # narrowed by _microsoft_settings
    request = http.build_request(
        "POST",
        f"{authority_url()}/{tenant_id}/oauth2/v2.0/token",
        data={
            "client_id": client_id,
            "client_secret": settings.ms_client_secret.get_secret_value(),
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        },
    )
    body = _json_object(_send(request, http))
    access_token = body.get("access_token")
    refresh_token = body.get("refresh_token")
    scope = body.get("scope")
    if not isinstance(access_token, str) or not access_token:
        raise OAuthFlowError("code_rejected")
    # No refresh token means offline_access was not granted, which the app cannot work without.
    if not isinstance(refresh_token, str) or not refresh_token:
        raise OAuthFlowError("scope_mismatch")
    if not isinstance(scope, str) or not REQUIRED_GRANTED_SCOPES <= _scope_names(scope):
        raise OAuthFlowError("scope_mismatch")
    return access_token, refresh_token, scope


def _read_profile(http: httpx.Client, access_token: str) -> tuple[str, str]:
    """Read the signed-in account from Graph `/me`.

    Returns:
        The Microsoft account id and the lower-case primary address.

    Raises:
        OAuthFlowError: `no_mailbox` if the account has no `mail` address (T-482 decision 5), plus
            the errors of _send.
    """
    request = http.build_request(
        "GET",
        f"{graph_base_url()}/me",
        params={"$select": "id,mail"},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    body = _json_object(_send(request, http))
    account_id = body.get("id")
    address = body.get("mail")
    if not isinstance(account_id, str) or not account_id:
        raise OAuthFlowError("code_rejected")
    if not isinstance(address, str) or "@" not in address:
        raise OAuthFlowError("no_mailbox")
    return account_id, address.strip().lower()


def complete_sign_in(
    code: str, code_verifier: str, *, client: httpx.Client | None = None
) -> VerifiedMailbox:
    """Finish a sign-in: exchange the code, check the granted scopes and read who signed in.

    The access token is used for the `/me` call and then dropped; only the refresh token is
    returned, and the caller must store it through `token_store.save_refresh_token`.

    Args:
        code: The authorization code Microsoft put on the callback.
        code_verifier: The PKCE verifier returned by `consume_state`.
        client: An HTTP client to use instead of a new one (tests pass a mock transport).

    Returns:
        The verified address, account id, refresh token and granted scope.

    Raises:
        OAuthFlowError: `code_rejected`, `microsoft_unavailable`, `scope_mismatch` or `no_mailbox`.
        RuntimeError: If the Microsoft settings are missing (see _microsoft_settings).
    """
    with _http(client) as http:
        access_token, refresh_token, scope = _exchange_code(http, code, code_verifier)
        account_id, address = _read_profile(http, access_token)
    return VerifiedMailbox(
        address=address,
        microsoft_account_id=account_id,
        refresh_token=refresh_token,
        scope=scope,
    )
