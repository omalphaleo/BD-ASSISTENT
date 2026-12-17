"""Tests for mail/graph_client.py: the Graph calls and the refresh-token call (M7-A3).

Needed to prove every call uses the right path, headers and body, that failures become the right
GraphError, that a 401 is retried exactly once with a fresh token, and that no token, body or mail
text leaks into an error, repr or log. Microsoft is replaced by httpx.MockTransport answering with
synthetic JSON files in tests/fixtures/graph/a3_*.json; nothing touches the network or database.
"""

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.mail import graph_client
from app.mail.connection_contracts import (
    GraphAuthError,
    GraphError,
    GraphPermanentError,
    GraphThrottledError,
    GraphTransientError,
)
from app.mail.graph_client import (
    MAX_INLINE_ATTACHMENT_BYTES,
    READ_TIMEOUT_SECONDS,
    WRITE_TIMEOUT_SECONDS,
    GraphClient,
    request_access_token,
)
from app.mail.graph_errors import GraphDeltaResetError, GraphNotFoundError
from app.mail.rendering import MATCH_HEADER

FIXTURES = Path(__file__).parent / "fixtures" / "graph"
ACCESS = "synthetic-access-token"
FRESH_ACCESS = "synthetic-fresh-access-token"
CLIENT_SECRET = "synthetic-client-secret"
REFRESH = "synthetic-refresh-token"
DRAFT_ID = "AAMkSynthDraft-1="

Handler = Callable[[httpx.Request], httpx.Response]


def fixture(name: str, status: int = 200, headers: dict[str, str] | None = None) -> httpx.Response:
    """A mock Microsoft answer built from a synthetic JSON fixture file."""
    return httpx.Response(
        status, json=json.loads((FIXTURES / name).read_text(encoding="utf-8")), headers=headers
    )


class FakeTokens:
    """Stands in for graph_tokens: a first token, then a fresh one after a forced refresh.

    Records every call so a test can prove how often a refresh was requested.
    """

    def __init__(self) -> None:
        self.force_flags: list[bool] = []

    def __call__(self, *, force_refresh: bool = False) -> str:
        self.force_flags.append(force_refresh)
        return FRESH_ACCESS if force_refresh else ACCESS


def make_client(handler: Handler, tokens: FakeTokens | None = None) -> GraphClient:
    """A GraphClient wired to a mock Microsoft that runs `handler` for every request."""
    return GraphClient(
        tokens or FakeTokens(), http=httpx.Client(transport=httpx.MockTransport(handler))
    )


def answer(response: httpx.Response) -> Handler:
    """A handler that always returns this response."""
    return lambda request: response


def never_called(request: httpx.Request) -> httpx.Response:
    """A handler for tests where no request may be made at all."""
    raise AssertionError("no request may be made here")


@pytest.fixture(autouse=True)
def microsoft_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for the MS_* environment: a configured single-tenant confidential client."""
    settings = Settings.model_construct(
        ms_client_id="synthetic-client-id",
        ms_client_secret=SecretStr(CLIENT_SECRET),
        ms_tenant_id="synthetic-tenant",
    )
    monkeypatch.setattr(graph_client, "get_settings", lambda: settings)


# --- token endpoint ---------------------------------------------------------------------------


def refresh_with(handler: Handler) -> graph_client.TokenGrant:
    """Run request_access_token against a mock token endpoint."""
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        return request_access_token(REFRESH, client=http)


def test_refresh_sends_the_refresh_grant_and_returns_a_rotated_token() -> None:
    """The refresh call posts the grant with the secret and reads the new tokens and scope."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return fixture("a3_refresh_rotated.json")

    grant = refresh_with(handler)
    form = dict(item.split("=", 1) for item in seen[0].content.decode().split("&"))
    assert seen[0].url.path == "/synthetic-tenant/oauth2/v2.0/token"
    assert form["grant_type"] == "refresh_token"
    assert form["client_secret"] == CLIENT_SECRET
    assert form["refresh_token"] == REFRESH
    assert seen[0].extensions["timeout"]["read"] == READ_TIMEOUT_SECONDS
    assert grant.access_token == "synthetic-access-token-2"
    assert grant.refresh_token == "synthetic-refresh-token-rotated"
    assert grant.expires_in_seconds == 3599
    assert grant.scope is not None and "Mail.Send" in grant.scope


def test_refresh_without_rotation_returns_no_new_refresh_token() -> None:
    """When Microsoft does not rotate the refresh token, the grant carries None."""
    grant = refresh_with(answer(fixture("a3_refresh_same_token.json")))
    assert grant.refresh_token is None
    assert grant.scope is None


def test_refresh_invalid_grant_asks_for_reconnect() -> None:
    """A revoked grant raises GraphAuthError (non-retryable, reconnect)."""
    with pytest.raises(GraphAuthError) as caught:
        refresh_with(answer(fixture("a3_refresh_invalid_grant.json", 400)))
    assert caught.value.retryable is False
    assert caught.value.reason == "reconnect_needed"


def test_refresh_configuration_error_is_permanent_and_keeps_its_code() -> None:
    """A wrong client secret raises GraphPermanentError with the OAuth code as the reason."""
    with pytest.raises(GraphPermanentError) as caught:
        refresh_with(answer(fixture("a3_refresh_invalid_client.json", 401)))
    assert caught.value.reason == "invalid_client"


def test_refresh_server_error_and_throttle_are_retryable() -> None:
    """5xx is transient and 429 is throttled with its Retry-After."""
    with pytest.raises(GraphTransientError):
        refresh_with(answer(httpx.Response(503)))
    with pytest.raises(GraphThrottledError) as caught:
        refresh_with(answer(httpx.Response(429, headers={"Retry-After": "11"})))
    assert caught.value.retry_after_seconds == 11


def test_refresh_answer_without_an_access_token_is_transient() -> None:
    """A 200 with no access token is a malformed answer, treated as retryable."""
    with pytest.raises(GraphTransientError) as caught:
        refresh_with(answer(httpx.Response(200, json={"expires_in": 3599})))
    assert caught.value.reason == "malformed_response"


def test_refresh_without_microsoft_settings_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Called in mock mode (no MS_* settings): RuntimeError, not a request to Microsoft."""
    monkeypatch.setattr(graph_client, "get_settings", lambda: Settings.model_construct())
    with pytest.raises(RuntimeError, match="MAIL_PROVIDER=graph"):
        request_access_token(REFRESH)


# --- calls ------------------------------------------------------------------------------------


def test_create_draft_posts_the_message_with_our_id_and_match_header() -> None:
    """create_draft posts to /me/messages with Message-ID, match header and immutable-id Prefer."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return fixture("a3_message_draft.json", 201)

    draft = make_client(handler).create_draft(
        subject="Hello",
        html_body="<p>Hi</p>",
        to_address="prospect@example.org",
        internet_message_id="<draft-1@example.com>",
        match_token="match-1",
    )
    request = seen[0]
    body = json.loads(request.content)
    assert (request.method, request.url.path) == ("POST", "/v1.0/me/messages")
    assert request.headers["Authorization"] == f"Bearer {ACCESS}"
    assert request.headers["Prefer"] == 'IdType="ImmutableId"'
    assert request.extensions["timeout"]["read"] == WRITE_TIMEOUT_SECONDS
    assert body["internetMessageId"] == "<draft-1@example.com>"
    assert body["internetMessageHeaders"] == [{"name": MATCH_HEADER, "value": "match-1"}]
    assert body["toRecipients"] == [{"emailAddress": {"address": "prospect@example.org"}}]
    assert body["body"] == {"contentType": "HTML", "content": "<p>Hi</p>"}
    assert draft.id == DRAFT_ID
    assert draft.is_draft is True
    assert draft.from_address == "rep@example.com"  # lower-cased
    assert draft.received_at is not None and draft.received_at.tzinfo is not None


def test_create_reply_draft_uses_create_reply_on_the_parent() -> None:
    """A follow-up creates a reply draft on the parent message so Graph builds the thread."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return fixture("a3_message_draft.json", 201)

    make_client(handler).create_reply_draft(
        "AAMkParent-9=", html_body="<p>Re</p>", internet_message_id="<r@x>", match_token="m"
    )
    assert seen[0].url.path == "/v1.0/me/messages/AAMkParent-9=/createReply"
    message = json.loads(seen[0].content)["message"]
    assert message["internetMessageId"] == "<r@x>"
    assert message["internetMessageHeaders"] == [{"name": MATCH_HEADER, "value": "m"}]


def test_create_reply_draft_names_the_recipient_only_when_given() -> None:
    """M7-A4: an explicit to_address becomes toRecipients; without one the body has none."""
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content)["message"])
        return fixture("a3_message_draft.json", 201)

    client = make_client(handler)
    client.create_reply_draft(
        "P1", html_body="<p>x</p>", internet_message_id="<r@x>", match_token="m"
    )
    client.create_reply_draft(
        "P1",
        html_body="<p>x</p>",
        internet_message_id="<r@x>",
        match_token="m",
        to_address="prospect@example.com",
    )

    assert "toRecipients" not in bodies[0]
    assert bodies[1]["toRecipients"] == [{"emailAddress": {"address": "prospect@example.com"}}]


def test_add_attachment_posts_base64_content() -> None:
    """A small file is posted as a base64 fileAttachment on the draft."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={})

    make_client(handler).add_attachment(
        DRAFT_ID, filename="a.pdf", content_type="application/pdf", content=b"abc"
    )
    body = json.loads(seen[0].content)
    assert seen[0].url.path == f"/v1.0/me/messages/{DRAFT_ID}/attachments"
    assert body["@odata.type"] == "#microsoft.graph.fileAttachment"
    assert body["contentBytes"] == "YWJj"
    assert body["name"] == "a.pdf"


def test_oversized_attachment_fails_before_any_request() -> None:
    """A file over the inline limit raises attachment_too_large and makes no HTTP call."""
    with pytest.raises(GraphPermanentError) as caught:
        make_client(never_called).add_attachment(
            DRAFT_ID,
            filename="big.bin",
            content_type="application/octet-stream",
            content=b"x" * (MAX_INLINE_ATTACHMENT_BYTES + 1),
        )
    assert caught.value.reason == "attachment_too_large"
    assert caught.value.retryable is False


def test_send_draft_posts_to_the_send_endpoint() -> None:
    """send_draft posts to /send; a 202 answer with no body is success."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202)

    make_client(handler).send_draft(DRAFT_ID)
    assert (seen[0].method, seen[0].url.path) == ("POST", f"/v1.0/me/messages/{DRAFT_ID}/send")
    assert seen[0].extensions["timeout"]["read"] == WRITE_TIMEOUT_SECONDS


def test_send_mail_posts_one_html_message_and_saves_it_to_sent_items() -> None:
    """send_mail posts a single /me/sendMail call with the HTML body and no thread headers."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202)

    make_client(handler).send_mail(subject="Hello", html_body="<p>Hi</p>", to_address="a@x.test")
    assert (seen[0].method, seen[0].url.path) == ("POST", "/v1.0/me/sendMail")
    assert seen[0].extensions["timeout"]["read"] == WRITE_TIMEOUT_SECONDS
    body = json.loads(seen[0].content)
    assert body["saveToSentItems"] is True
    assert body["message"] == {
        "subject": "Hello",
        "body": {"contentType": "HTML", "content": "<p>Hi</p>"},
        "toRecipients": [{"emailAddress": {"address": "a@x.test"}}],
    }


def test_send_mail_failures_are_typed() -> None:
    """send_mail maps a 429 to the throttled error and a 500 to a retryable transient error."""
    with pytest.raises(GraphThrottledError):
        make_client(lambda r: httpx.Response(429, headers={"Retry-After": "7"})).send_mail(
            subject="s", html_body="b", to_address="a@x.test"
        )
    with pytest.raises(GraphTransientError):
        make_client(lambda r: httpx.Response(500)).send_mail(
            subject="s", html_body="b", to_address="a@x.test"
        )


def test_send_draft_not_found_raises_so_recovery_can_decide() -> None:
    """A 404 on send (draft gone, maybe already sent) raises GraphNotFoundError, not None."""
    with pytest.raises(GraphNotFoundError):
        make_client(answer(fixture("a3_error_item_not_found.json", 404))).send_draft(DRAFT_ID)


def test_get_message_returns_the_message_and_none_on_404() -> None:
    """get_message parses a message; a 404 means "no such message" and returns None."""
    sent = make_client(answer(fixture("a3_message_sent.json"))).get_message(DRAFT_ID)
    assert sent is not None
    assert (sent.is_draft, sent.sent_at is not None) == (False, True)
    missing = make_client(answer(fixture("a3_error_item_not_found.json", 404)))
    assert missing.get_message(DRAFT_ID) is None


def test_get_message_other_errors_still_raise() -> None:
    """Only 404 is "not found"; a 500 raises GraphTransientError."""
    with pytest.raises(GraphTransientError):
        make_client(answer(httpx.Response(500))).get_message(DRAFT_ID)


def test_list_sent_items_filters_by_message_id_and_escapes_quotes() -> None:
    """The Sent Items lookup filters on internetMessageId and doubles any single quote."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return fixture("a3_sent_items.json")

    found = make_client(handler).list_sent_items("<o'brien@example.com>")
    assert seen[0].url.path == "/v1.0/me/mailFolders/sentitems/messages"
    assert seen[0].url.params["$filter"] == "internetMessageId eq '<o''brien@example.com>'"
    assert [message.id for message in found] == [DRAFT_ID]
    assert make_client(answer(fixture("a3_sent_items_empty.json"))).list_sent_items("<x@y>") == ()


def test_delta_first_page_then_final_page() -> None:
    """The first page parses mail (skipping deleted) and a next link; the last gives the cursor."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        name = "a3_delta_final.json" if "skiptoken" in str(request.url) else "a3_delta_page1.json"
        return fixture(name)

    client = make_client(handler)
    first = client.delta_messages()
    assert seen[0].url.path == "/v1.0/me/mailFolders/inbox/messages/delta"
    assert seen[0].headers["Prefer"] == (
        'IdType="ImmutableId", odata.maxpagesize=50, outlook.body-content-type="text"'
    )
    assert "$filter" not in seen[0].url.params
    assert [message.id for message in first.messages] == ["AAMkSynthIn-1="]  # @removed is skipped
    assert first.messages[0].from_address == "prospect@example.org"
    assert (MATCH_HEADER, "synthetic-match") in first.messages[0].headers
    assert first.delta_link is None and first.next_link is not None
    last = client.delta_messages(first.next_link)
    assert last.messages == () and last.next_link is None
    assert last.delta_link is not None and "deltatoken" in last.delta_link


def test_delta_since_filters_a_new_round_but_not_a_followed_link() -> None:
    """`since` becomes a UTC receivedDateTime filter on a new round and is ignored with a link."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return fixture("a3_delta_final.json")

    client = make_client(handler)
    since = datetime(2026, 12, 15, 12, 30, 5, tzinfo=timezone(timedelta(hours=2)))
    client.delta_messages(since=since)
    assert seen[0].url.params["$filter"] == "receivedDateTime ge 2026-12-15T10:30:05Z"
    link = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta?$skiptoken=s"
    client.delta_messages(link, since=since)
    assert "$filter" not in seen[1].url.params


def test_delta_expired_token_raises_the_reset_error() -> None:
    """HTTP 410 on a stored delta link raises GraphDeltaResetError so A6 can resync."""
    link = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta?$deltatoken=old"
    with pytest.raises(GraphDeltaResetError):
        make_client(answer(fixture("a3_error_sync_state.json", 410))).delta_messages(link)


@pytest.mark.parametrize(
    "link", ["https://evil.example.com/steal", "http://graph.microsoft.com/v1.0/x", "/relative"]
)
def test_delta_refuses_a_link_that_is_not_graph(link: str) -> None:
    """A link outside Graph raises untrusted_link and makes no request (the token is not sent)."""
    with pytest.raises(GraphPermanentError) as caught:
        make_client(never_called).delta_messages(link)
    assert caught.value.reason == "untrusted_link"


@pytest.mark.parametrize("bad_id", ["", "abc/def", "abc?x=1", "a b", "a#b", "a%2Fb"])
def test_a_message_id_cannot_change_the_request_path(bad_id: str) -> None:
    """An id with a slash, query mark, space, hash or percent is refused before any request."""
    with pytest.raises(GraphPermanentError) as caught:
        make_client(never_called).get_message(bad_id)
    assert caught.value.reason == "invalid_id"


# --- 401, failure injection -------------------------------------------------------------------


def test_a_401_is_retried_once_with_a_forced_fresh_token() -> None:
    """401 then success: one retry, the second request carries the fresh token, result returned."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken"}})
        return fixture("a3_message_sent.json")

    tokens = FakeTokens()
    message = make_client(handler, tokens).get_message(DRAFT_ID)
    assert message is not None
    assert tokens.force_flags == [False, True]
    assert [r.headers["Authorization"] for r in seen] == [
        f"Bearer {ACCESS}",
        f"Bearer {FRESH_ACCESS}",
    ]


def test_two_401s_in_a_row_raise_reconnect_needed_after_one_retry() -> None:
    """A fresh token that is still refused is not retried again: GraphAuthError, two requests."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401)

    with pytest.raises(GraphAuthError) as caught:
        make_client(handler).send_draft(DRAFT_ID)
    assert calls == 2
    assert caught.value.reason == "reconnect_needed"


def test_429_raises_throttled_with_retry_after_and_never_sleeps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """429 raises GraphThrottledError with the header value; without it the wait is None."""
    monkeypatch.setattr("time.sleep", lambda seconds: pytest.fail("the client must never sleep"))
    with pytest.raises(GraphThrottledError) as with_header:
        make_client(answer(httpx.Response(429, headers={"Retry-After": "42"}))).send_draft(DRAFT_ID)
    assert with_header.value.retry_after_seconds == 42
    with pytest.raises(GraphThrottledError) as without:
        make_client(answer(httpx.Response(429))).send_draft(DRAFT_ID)
    assert without.value.retry_after_seconds is None


def test_server_error_is_transient_and_bad_recipient_is_permanent() -> None:
    """500 retries on the normal schedule; a 400 bad recipient fails fast and keeps Graph's code."""
    with pytest.raises(GraphTransientError):
        make_client(answer(httpx.Response(500))).send_draft(DRAFT_ID)
    with pytest.raises(GraphPermanentError) as caught:
        make_client(answer(fixture("a3_error_invalid_recipient.json", 400))).send_draft(DRAFT_ID)
    assert caught.value.reason == "errorinvalidrecipients"
    assert caught.value.retryable is False


def test_an_unsafe_graph_error_code_is_not_used_as_the_reason() -> None:
    """A code with spaces or punctuation is dropped; the generic reason is used instead."""
    with pytest.raises(GraphPermanentError) as caught:
        make_client(answer(fixture("a3_error_unsafe_code.json", 400))).send_draft(DRAFT_ID)
    assert caught.value.reason == "rejected_by_graph"


def test_timeout_and_network_faults_are_transient() -> None:
    """A read timeout and a connection error both become GraphTransientError(network_error)."""
    for fault in (httpx.ReadTimeout("t"), httpx.ConnectError("c")):

        def handler(request: httpx.Request, fault: httpx.HTTPError = fault) -> httpx.Response:
            raise fault

        with pytest.raises(GraphTransientError) as caught:
            make_client(handler).send_draft(DRAFT_ID)
        assert caught.value.reason == "network_error"
        assert caught.value.__cause__ is None  # the original error (and its URL) is not chained


def test_malformed_success_answers_are_transient() -> None:
    """A 200 whose body is not the expected JSON raises GraphTransientError(malformed_response)."""
    with pytest.raises(GraphTransientError):
        make_client(answer(httpx.Response(200, json={"no": "id"}))).get_message(DRAFT_ID)
    with pytest.raises(GraphTransientError):
        make_client(answer(httpx.Response(200, json={"value": "x"}))).list_sent_items("<a@b>")


# --- secrecy ----------------------------------------------------------------------------------


def test_no_token_or_mail_text_appears_in_logs_errors_or_repr(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Tokens, secret, mail text and the body of an error answer stay out of every output."""
    secrets = [ACCESS, FRESH_ACCESS, CLIENT_SECRET, REFRESH, "alice@example.com"]
    outputs: list[str] = []
    with caplog.at_level(logging.DEBUG):
        message = make_client(answer(fixture("a3_message_draft.json"))).get_message(DRAFT_ID)
        grant = refresh_with(answer(fixture("a3_refresh_rotated.json")))
        outputs += [repr(message), repr(grant)]
        for response in (
            fixture("a3_error_invalid_recipient.json", 400),
            fixture("a3_error_item_not_found.json", 404),
            httpx.Response(401, json={"error": {"code": "X", "message": REFRESH}}),
        ):
            with pytest.raises(GraphError) as caught:
                make_client(answer(response)).send_draft(DRAFT_ID)
            outputs.append(repr(caught.value) + str(caught.value))
    outputs.append(caplog.text)
    assert "Synthetic" not in repr(message)  # subject and body are excluded from repr
    assert "synthetic-access-token-2" not in repr(grant)
    for text in outputs:
        for secret in secrets:
            assert secret not in text
    # The client adds no log line of its own. (httpx itself logs each request URL at INFO; that
    # is the library's behaviour and holds no token, so only this app's loggers are checked.)
    assert [r for r in caplog.records if r.name.startswith("app")] == []
