"""The one place that talks HTTP to Microsoft Graph and its token endpoint (M7-A3).

Needed so every other module sees plain Python calls and typed errors: the sender (A4), crash
recovery (A5) and the inbound source (A6) call GraphClient methods and catch GraphError, and never
see a URL, header or status code. Together with `oauth.py` this is one of only two files allowed to
import an HTTP client (network guard in test_m5_imports.py). The token-refresh call lives here, not
in `graph_tokens.py`, so that guard stays at two files (T-497 decision 1).
Nothing here sleeps or puts a token, URL, response body or mail text into an error. Each call adds
one row to the daily call log (T-687): method, path without query or IDs, status and duration.
The Microsoft addresses come from `graph_base_url()` and `authority_url()`: the real ones, unless
the test-only MS_GRAPH_BASE_URL / MS_AUTHORITY_URL settings point them at a local fake (M7-B9
browser journey; the settings are refused when APP_ENV=production).
"""

import base64
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final, Protocol

import httpx

from app.config import get_settings
from app.core.clock import now
from app.core.daily_call_logger import log_call
from app.mail.connection_contracts import (
    GRAPH_SCOPES,
    GraphPermanentError,
    GraphTransientError,
)
from app.mail.graph_errors import (
    GraphNotFoundError,
    error_from_response,
    error_from_token_response,
    safe_error_code,
)
from app.mail.rendering import MATCH_HEADER

__all__ = [
    "GRAPH_BASE_URL",
    "authority_url",
    "graph_base_url",
    "MAX_INLINE_ATTACHMENT_BYTES",
    "READ_TIMEOUT_SECONDS",
    "WRITE_TIMEOUT_SECONDS",
    "DeltaPage",
    "GraphClient",
    "GraphMessage",
    "HttpClient",
    "TokenGrant",
    "TokenProvider",
    "log_graph_call",
    "request_access_token",
]

# Alias so other mail modules can type an injected client without importing httpx themselves
# (the network guard allows that import in this file only).
HttpClient = httpx.Client

GRAPH_BASE_URL: Final = "https://graph.microsoft.com/v1.0"
_AUTHORITY: Final = "https://login.microsoftonline.com"


def graph_base_url() -> str:
    """Graph API base address: the real one unless the test-only MS_GRAPH_BASE_URL is set."""
    override = get_settings().ms_graph_base_url
    return override.rstrip("/") if override else GRAPH_BASE_URL


def authority_url() -> str:
    """Sign-in base address: the real one unless the test-only MS_AUTHORITY_URL is set."""
    override = get_settings().ms_authority_url
    return override.rstrip("/") if override else _AUTHORITY


# T-497 decision 8 (estimates; no tenant to measure against, tune in the A9 smoke test): reads,
# lookups, delta pages and token refresh are small; creating a draft with a file or sending it
# can take much longer.
READ_TIMEOUT_SECONDS: Final = 15.0
WRITE_TIMEOUT_SECONDS: Final = 60.0

# Graph accepts a file this small with one plain POST; larger files need an upload session, which
# is not built (T-497 decision 3). Kept a little under 3 MiB so base64 growth stays within limits.
MAX_INLINE_ATTACHMENT_BYTES: Final = 3_000_000

DELTA_PAGE_SIZE: Final = 50
SENT_LOOKUP_LIMIT: Final = 5
DEFAULT_ACCESS_TOKEN_SECONDS: Final = 3600
# A long path segment holding a digit is a message, attachment or tenant ID.
_ID_SEGMENT: Final = re.compile(r"/(?=[^/]*\d)[^/]{25,}")

# Immutable ids keep their value when a draft moves to Sent Items (spike 03), which is what lets
# a crashed send be found again.
_IMMUTABLE_ID_PREFER: Final = 'IdType="ImmutableId"'
# Delta reads ask Graph for plain-text bodies (T-520 decision 3), so reply and bounce detection
# never see HTML, and for pages of DELTA_PAGE_SIZE messages.
_DELTA_PREFER: Final = (
    f'{_IMMUTABLE_ID_PREFER}, odata.maxpagesize={DELTA_PAGE_SIZE}, outlook.body-content-type="text"'
)
_MESSAGE_FIELDS: Final = (
    "id,internetMessageId,conversationId,subject,from,body,receivedDateTime,sentDateTime,"
    "isDraft,internetMessageHeaders"
)
# Characters a Graph message id may contain; anything else (a slash, query mark, space) is refused
# so an id can never change the path of the request.
_ID_ALLOWED: Final = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_=+.~"
)


class TokenProvider(Protocol):
    """Gives a client the access token of its mailbox (implemented by `graph_tokens`)."""

    def __call__(self, *, force_refresh: bool = False) -> str:
        """The current access token; `force_refresh` discards any cached one (after a 401).

        Raises:
            GraphError: If no token can be obtained (reconnect needed, Microsoft unavailable).
        """
        ...


@dataclass(frozen=True)
class TokenGrant:
    """What the token endpoint returned for a refresh-token grant.

    Attributes:
        access_token: The short-lived bearer token; memory only, never stored.
        expires_in_seconds: Its lifetime as Microsoft stated it.
        refresh_token: A new refresh token when Microsoft rotated it, else None.
        scope: The granted scopes, space separated, if Microsoft stated them.
    """

    # repr=False on every secret: a printed or logged grant must never show a token.
    access_token: str = field(repr=False)
    expires_in_seconds: int
    refresh_token: str | None = field(default=None, repr=False)
    scope: str | None = None


@dataclass(frozen=True)
class GraphMessage:
    """One Graph message (a draft, a sent mail or an inbox mail), reduced to what the app uses.

    Mail content fields are excluded from repr so a logged message never shows them.

    Attributes:
        id: Graph's (immutable) message id.
        internet_message_id: The RFC 5322 Message-ID, if Graph reported one.
        conversation_id: Graph's conversation id.
        is_draft: True while the message has not been sent.
        received_at: When it arrived (inbox mail), UTC.
        sent_at: When it was sent, UTC.
        subject: Subject line.
        from_address: The sender's address, lower-case.
        body_content_type: `html` or `text`.
        body_content: The body as Graph holds it.
        headers: Internet headers as (name, value) pairs; present only when requested.
    """

    id: str
    internet_message_id: str | None
    conversation_id: str | None
    is_draft: bool
    received_at: datetime | None
    sent_at: datetime | None
    subject: str = field(default="", repr=False)
    from_address: str | None = field(default=None, repr=False)
    body_content_type: str | None = field(default=None, repr=False)
    body_content: str = field(default="", repr=False)
    headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class DeltaPage:
    """One page of an inbox delta query.

    Attributes:
        messages: New or changed messages on this page (deleted ones are left out).
        next_link: Full URL of the next page, when there is one.
        delta_link: Full URL to store as the cursor once the last page is read.
    """

    messages: tuple[GraphMessage, ...]
    next_link: str | None
    delta_link: str | None


@contextmanager
def _http(client: httpx.Client | None) -> Iterator[httpx.Client]:
    """Yield the given client, or a short-lived one that is closed afterwards."""
    if client is not None:
        yield client
        return
    with httpx.Client() as own_client:
        yield own_client


def log_graph_call(
    request: httpx.Request, started: float, response: httpx.Response | None
) -> None:
    """Add one Microsoft call to the daily log: never its query, headers or body.

    Args:
        request: What was sent; only the method and path are used.
        started: time.perf_counter() from just before sending.
        response: The answer, or None for a network failure.
    """
    ok = response is not None and response.is_success
    notes = None
    if response is None:
        notes = "network_error"
    elif not ok:
        body = _json_body(response)
        error = body.get("error") if body else None
        # Graph nests the code under error.code; the token endpoint sends error as a string.
        notes = safe_error_code(error.get("code") if isinstance(error, dict) else error)
    log_call(
        call_type="MS_GRAPH",
        action=f"{request.method} {_ID_SEGMENT.sub('/{id}', request.url.path)}",
        status="SUCCESS" if ok else "ERROR",
        status_code=None if response is None else response.status_code,
        latency_ms=(time.perf_counter() - started) * 1000,
        notes=notes,
    )


def _send_once(http: httpx.Client, request: httpx.Request) -> httpx.Response:
    """Send one request, turning every network fault into a transient error.

    Raises:
        GraphTransientError: On a timeout or any transport failure.
    """
    started = time.perf_counter()
    try:
        response = http.send(request)
    except httpx.HTTPError:
        log_graph_call(request, started, None)
        # `from None`: the original error can carry the request URL and adds nothing useful.
        raise GraphTransientError("network_error") from None
    log_graph_call(request, started, response)
    return response


def _json_body(response: httpx.Response) -> dict[str, object] | None:
    """The response body as a JSON object, or None if it is empty or anything else."""
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _graph_error_code(response: httpx.Response) -> str | None:
    """Graph's `error.code` from an error body, if it is a plain code."""
    body = _json_body(response)
    error = body.get("error") if body else None
    return safe_error_code(error.get("code")) if isinstance(error, dict) else None


def _check_id(value: str) -> str:
    """Return a message id unchanged if it is safe to put in a URL path.

    Raises:
        GraphPermanentError: `invalid_id` for an empty id or one with an unexpected character.
    """
    if not value or not set(value) <= _ID_ALLOWED:
        raise GraphPermanentError("invalid_id")
    return value


def _parse_time(value: object) -> datetime | None:
    """A Graph timestamp as an aware UTC datetime, or None if absent or unreadable."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _parse_message(item: object) -> GraphMessage:
    """Build a GraphMessage from one JSON object of a Graph answer.

    Raises:
        GraphTransientError: `malformed_response` if the item has no usable id.
    """
    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
        raise GraphTransientError("malformed_response")
    sender = item.get("from")
    address = None
    if isinstance(sender, dict) and isinstance(sender.get("emailAddress"), dict):
        raw_address = sender["emailAddress"].get("address")
        address = raw_address.strip().lower() if isinstance(raw_address, str) else None
    body = item.get("body") if isinstance(item.get("body"), dict) else {}
    content_type = body.get("contentType")
    content = body.get("content")
    raw_headers = item.get("internetMessageHeaders")
    headers = tuple(
        (header["name"], header["value"])
        for header in (raw_headers if isinstance(raw_headers, list) else [])
        if isinstance(header, dict)
        and isinstance(header.get("name"), str)
        and isinstance(header.get("value"), str)
    )
    message_id = item.get("internetMessageId")
    conversation_id = item.get("conversationId")
    return GraphMessage(
        id=item["id"],
        internet_message_id=message_id if isinstance(message_id, str) else None,
        conversation_id=conversation_id if isinstance(conversation_id, str) else None,
        is_draft=item.get("isDraft") is True,
        received_at=_parse_time(item.get("receivedDateTime")),
        sent_at=_parse_time(item.get("sentDateTime")),
        subject=item["subject"] if isinstance(item.get("subject"), str) else "",
        from_address=address,
        body_content_type=content_type.lower() if isinstance(content_type, str) else None,
        body_content=content if isinstance(content, str) else "",
        headers=headers,
    )


def _microsoft_settings() -> tuple[str, str, str]:
    """The client id, tenant id and client secret for the token endpoint.

    Raises:
        RuntimeError: If they are missing, which config.py only allows while MAIL_PROVIDER is
            `mock`; Graph calls must not run in that mode.
    """
    settings = get_settings()
    if not settings.ms_client_id or not settings.ms_tenant_id or settings.ms_client_secret is None:
        raise RuntimeError("Microsoft Graph calls need MAIL_PROVIDER=graph and MS_* settings")
    return (
        settings.ms_client_id,
        settings.ms_tenant_id,
        settings.ms_client_secret.get_secret_value(),
    )


def request_access_token(refresh_token: str, *, client: httpx.Client | None = None) -> TokenGrant:
    """Exchange a refresh token for a new access token (and possibly a rotated refresh token).

    Args:
        refresh_token: The plain refresh token from `token_store`.
        client: An HTTP client to use instead of a new one (tests pass a mock transport).

    Returns:
        The grant; the caller stores a rotated refresh token and caches the access token.

    Raises:
        GraphAuthError: The grant was revoked or expired (`invalid_grant` and similar): reconnect.
        GraphPermanentError: Microsoft rejected the request for another reason (for example a
            wrong client secret).
        GraphThrottledError: HTTP 429.
        GraphTransientError: Network fault, timeout, 5xx or a malformed answer.
        RuntimeError: If the Microsoft settings are missing (see _microsoft_settings).
    """
    client_id, tenant_id, client_secret = _microsoft_settings()
    with _http(client) as http:
        request = http.build_request(
            "POST",
            f"{authority_url()}/{tenant_id}/oauth2/v2.0/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "scope": " ".join(GRAPH_SCOPES),
            },
            timeout=READ_TIMEOUT_SECONDS,
        )
        response = _send_once(http, request)
    body = _json_body(response)
    if response.status_code != 200:
        oauth_error = safe_error_code(body.get("error")) if body else None
        raise error_from_token_response(
            response.status_code, oauth_error, response.headers.get("Retry-After"), now()
        )
    access_token = body.get("access_token") if body else None
    if not body or not isinstance(access_token, str) or not access_token:
        raise GraphTransientError("malformed_response")
    expires_in = body.get("expires_in")
    rotated = body.get("refresh_token")
    scope = body.get("scope")
    return TokenGrant(
        access_token=access_token,
        expires_in_seconds=expires_in
        if isinstance(expires_in, int) and expires_in > 0
        else DEFAULT_ACCESS_TOKEN_SECONDS,
        refresh_token=rotated if isinstance(rotated, str) and rotated else None,
        scope=scope if isinstance(scope, str) and scope else None,
    )


class GraphClient:
    """Graph calls for one mailbox, made with that mailbox's delegated token (`/me/...` paths).

    The token comes from a TokenProvider, so the client never sees a refresh token. Every call
    sends the immutable-id preference, retries once with a fresh token after a 401, and turns every
    failure into a GraphError. It never sleeps: a 429 is raised with its Retry-After (T-497
    decision 4) and the caller decides what to do.
    """

    def __init__(self, token_provider: TokenProvider, *, http: httpx.Client | None = None) -> None:
        """Create a client.

        Args:
            token_provider: Supplies this mailbox's access token.
            http: An HTTP client to use instead of a short-lived one per call (tests pass a mock
                transport).
        """
        self._token_provider = token_provider
        self._http = http

    def _request(
        self,
        method: str,
        url: str,
        *,
        timeout: float,
        params: dict[str, str] | None = None,
        json: dict[str, object] | None = None,
        prefer: str = _IMMUTABLE_ID_PREFER,
    ) -> httpx.Response:
        """Make one authorised call and return the successful (2xx) response.

        A 401 triggers exactly one retry with a freshly obtained token; a second 401 is raised
        as GraphAuthError by the normal mapping.

        Raises:
            GraphError: Any failure, already classified (see graph_errors.error_from_response).
        """
        with _http(self._http) as http:
            response: httpx.Response | None = None
            for force_refresh in (False, True):
                token = self._token_provider(force_refresh=force_refresh)
                request = http.build_request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {token}", "Prefer": prefer},
                    timeout=timeout,
                )
                response = _send_once(http, request)
                if response.status_code != 401:
                    break
        assert response is not None  # the loop runs at least once
        if response.is_success:
            return response
        raise error_from_response(
            response.status_code,
            _graph_error_code(response),
            response.headers.get("Retry-After"),
            now(),
        )

    def _message(self, response: httpx.Response) -> GraphMessage:
        """Parse a response that holds one message object."""
        return _parse_message(_json_body(response))

    def create_draft(
        self,
        *,
        subject: str,
        html_body: str,
        to_address: str,
        internet_message_id: str,
        match_token: str,
    ) -> GraphMessage:
        """Create a new-conversation draft (step 1) carrying our Message-ID and match header.

        The custom header can only be set when the message is created (spike 03), so it is part of
        this call. The sender stores the returned id before sending (A4).

        Raises:
            GraphError: Any failure.
        """
        response = self._request(
            "POST",
            f"{graph_base_url()}/me/messages",
            timeout=WRITE_TIMEOUT_SECONDS,
            json={
                "subject": subject,
                "body": {"contentType": "HTML", "content": html_body},
                "toRecipients": [{"emailAddress": {"address": to_address}}],
                "internetMessageId": internet_message_id,
                "internetMessageHeaders": [{"name": MATCH_HEADER, "value": match_token}],
            },
        )
        return self._message(response)

    def create_reply_draft(
        self,
        parent_message_id: str,
        *,
        html_body: str,
        internet_message_id: str,
        match_token: str,
        to_address: str | None = None,
    ) -> GraphMessage:
        """Create a reply draft to an earlier message so Graph builds the thread headers.

        `to_address` sets the recipient explicitly (M7-A4): when the parent is a message we sent
        ourselves, a plain "reply" could otherwise address the sender, i.e. our own mailbox.

        Unverified against a real tenant (spike 03 lists it): whether `createReply` honours our
        body, Message-ID and match header in `message` is to be proven in A4/A9.

        Raises:
            GraphNotFoundError: The parent message no longer exists.
            GraphError: Any other failure.
        """
        message: dict[str, object] = {
            "body": {"contentType": "HTML", "content": html_body},
            "internetMessageId": internet_message_id,
            "internetMessageHeaders": [{"name": MATCH_HEADER, "value": match_token}],
        }
        if to_address is not None:
            message["toRecipients"] = [{"emailAddress": {"address": to_address}}]
        response = self._request(
            "POST",
            f"{graph_base_url()}/me/messages/{_check_id(parent_message_id)}/createReply",
            timeout=WRITE_TIMEOUT_SECONDS,
            json={"message": message},
        )
        return self._message(response)

    def add_attachment(
        self, draft_id: str, *, filename: str, content_type: str, content: bytes
    ) -> None:
        """Attach one file to a draft with a plain POST.

        Raises:
            GraphPermanentError: `attachment_too_large` if the file is over the inline limit
                (no upload session exists, T-497 decision 3); fails before any request is made.
            GraphError: Any failure of the call itself.
        """
        if len(content) > MAX_INLINE_ATTACHMENT_BYTES:
            raise GraphPermanentError("attachment_too_large")
        self._request(
            "POST",
            f"{graph_base_url()}/me/messages/{_check_id(draft_id)}/attachments",
            timeout=WRITE_TIMEOUT_SECONDS,
            json={
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": filename,
                "contentType": content_type,
                "contentBytes": base64.b64encode(content).decode("ascii"),
            },
        )

    def send_draft(self, draft_id: str) -> None:
        """Send a draft. Microsoft answers 202 (accepted, not delivered).

        A timeout here may still mean the draft was accepted; the caller keeps the draft id and
        recovery (A5) looks it up before any retry.

        Raises:
            GraphNotFoundError: The draft is gone, which can mean it was already sent.
            GraphError: Any other failure.
        """
        self._request(
            "POST",
            f"{graph_base_url()}/me/messages/{_check_id(draft_id)}/send",
            timeout=WRITE_TIMEOUT_SECONDS,
        )

    def send_mail(self, *, subject: str, html_body: str, to_address: str) -> None:
        """Send one plain HTML email at once, saved in Sent Items (staff invites, M7-A8).

        Unlike the draft calls this has no stored id, thread header or match token: it is for
        mail between the app and its own staff, where a lost or doubled send needs no recovery.
        Microsoft answers 202 (accepted, not delivered).

        Raises:
            GraphError: Any failure, already classified.
        """
        self._request(
            "POST",
            f"{graph_base_url()}/me/sendMail",
            timeout=WRITE_TIMEOUT_SECONDS,
            json={
                "message": {
                    "subject": subject,
                    "body": {"contentType": "HTML", "content": html_body},
                    "toRecipients": [{"emailAddress": {"address": to_address}}],
                },
                "saveToSentItems": True,
            },
        )

    def get_message(self, message_id: str) -> GraphMessage | None:
        """One message by id, or None if Microsoft has no such message (HTTP 404).

        Raises:
            GraphError: Any failure other than "not found".
        """
        try:
            response = self._request(
                "GET",
                f"{graph_base_url()}/me/messages/{_check_id(message_id)}",
                timeout=READ_TIMEOUT_SECONDS,
                params={"$select": _MESSAGE_FIELDS},
            )
        except GraphNotFoundError:
            return None
        return self._message(response)

    def list_sent_items(self, internet_message_id: str) -> tuple[GraphMessage, ...]:
        """Messages in Sent Items with this Message-ID (empty if none), for crash recovery.

        Raises:
            GraphError: Any failure.
        """
        escaped = internet_message_id.replace("'", "''")  # OData string literals double the quote
        response = self._request(
            "GET",
            f"{graph_base_url()}/me/mailFolders/sentitems/messages",
            timeout=READ_TIMEOUT_SECONDS,
            params={
                "$filter": f"internetMessageId eq '{escaped}'",
                "$select": _MESSAGE_FIELDS,
                "$top": str(SENT_LOOKUP_LIMIT),
            },
        )
        body = _json_body(response)
        items = body.get("value") if body else None
        if not isinstance(items, list):
            raise GraphTransientError("malformed_response")
        return tuple(_parse_message(item) for item in items)

    def delta_messages(
        self, link: str | None = None, *, since: datetime | None = None
    ) -> DeltaPage:
        """One page of the Inbox delta query: the first page, or the page a stored link points to.

        Args:
            link: None to start a full round, or a `next_link` or stored `delta_link` from an
                earlier page. It must point at Graph: the bearer token is sent to it.
            since: For a new round only (no `link`): read mail received at or after this time, so
                a first sync or resync never walks the whole Inbox (T-520 decision 1). Ignored
                when `link` is given, because a Graph link already carries its own filter.

        Raises:
            GraphDeltaResetError: HTTP 410, the stored delta token expired (resync, FR9).
            GraphPermanentError: `untrusted_link` if the link is not a Graph URL.
            GraphError: Any other failure.
        """
        if link is None:
            params = {"$select": _MESSAGE_FIELDS}
            if since is not None:
                params["$filter"] = (
                    f"receivedDateTime ge {since.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"
                )
            response = self._request(
                "GET",
                f"{graph_base_url()}/me/mailFolders/inbox/messages/delta",
                timeout=READ_TIMEOUT_SECONDS,
                params=params,
                prefer=_DELTA_PREFER,
            )
        else:
            if not link.startswith(f"{graph_base_url()}/"):
                raise GraphPermanentError("untrusted_link")
            response = self._request(
                "GET",
                link,
                timeout=READ_TIMEOUT_SECONDS,
                prefer=_DELTA_PREFER,
            )
        body = _json_body(response)
        items = body.get("value") if body else None
        if not body or not isinstance(items, list):
            raise GraphTransientError("malformed_response")
        next_link = body.get("@odata.nextLink")
        delta_link = body.get("@odata.deltaLink")
        return DeltaPage(
            # A deleted item arrives as {"id", "@removed"}; it carries no mail, so it is skipped.
            messages=tuple(
                _parse_message(item)
                for item in items
                if isinstance(item, dict) and "@removed" not in item
            ),
            next_link=next_link if isinstance(next_link, str) else None,
            delta_link=delta_link if isinstance(delta_link, str) else None,
        )
