"""Tests of the HTTP fake Microsoft used by the M7 browser journey (M7-B9).

Needed because the Playwright journey is only as trustworthy as its fake: if `e2e_fake_microsoft`
misrouted a token, mixed two accounts' mail or left a delta link pointing at the real Microsoft,
the journey would fail for the wrong reason (or pass for the wrong one). These tests drive the
fake's HTTP surface with the app's own OAuth and Graph client code (a Starlette TestClient is an
httpx client, so it plugs straight in) and the test-only address overrides: sign-in redirect,
code exchange, refresh, send, reply delivery, delta links, and isolation between two accounts.
No network, synthetic data.
"""

from collections.abc import Iterator
from urllib.parse import parse_qs, urlparse

import e2e_fake_microsoft as fake_ms
import pytest
from fastapi.testclient import TestClient
from graph_fake_server import VALID_CODE, new_synthetic_key

from app.config import get_settings
from app.mail import graph_client, oauth
from app.mail.graph_client import GraphClient, graph_base_url

PUBLIC = "http://fake-microsoft.test"
REP, OTHER = "rep.one@example.com", "admin.two@example.com"
PROSPECT = "prospect@example.org"


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The fake's app as an httpx client, with the backend pointed at it through the overrides."""
    for name, value in {
        "MAIL_PROVIDER": "graph",
        "MS_CLIENT_ID": "synthetic-client-id",
        "MS_CLIENT_SECRET": "synthetic-client-secret",
        "MS_TENANT_ID": "synthetic-tenant",
        "MS_REDIRECT_URI": "http://localhost:8000/api/mail/oauth/callback",
        "MAIL_TOKEN_ENCRYPTION_KEY": new_synthetic_key(),
        "MS_AUTHORITY_URL": f"{PUBLIC}/login",
        "MS_GRAPH_BASE_URL": f"{PUBLIC}/graph/v1.0",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(fake_ms, "PUBLIC_URL", PUBLIC)
    get_settings.cache_clear()
    fake_ms.reset()  # the fake keeps its state in module globals, so start every test clean
    with TestClient(fake_ms.api, base_url=PUBLIC) as client:
        yield client
    fake_ms.reset()
    get_settings.cache_clear()


def _sign_in(http: TestClient, mail: str) -> oauth.VerifiedMailbox:
    """Choose the account, follow the authorize redirect, exchange the code like the callback."""
    assert http.post("/__test/sign-in-as", json={"mail": mail}).status_code == 200
    authorize = oauth.build_authorize_url("state-1", "challenge-1")
    assert authorize.startswith(f"{PUBLIC}/login/synthetic-tenant/oauth2/v2.0/authorize")
    redirect = http.get(authorize.removeprefix(PUBLIC), follow_redirects=False)
    assert redirect.status_code in (302, 307)
    target = urlparse(redirect.headers["location"])
    assert target.path == "/api/mail/oauth/callback"
    assert parse_qs(target.query) == {"code": [VALID_CODE], "state": ["state-1"]}
    return oauth.complete_sign_in(VALID_CODE, "verifier", client=http)


def _graph(http: TestClient, refresh_token: str) -> GraphClient:
    """A Graph client for an account: refresh token to access token, then the real client."""
    access = graph_client.request_access_token(refresh_token, client=http).access_token
    return GraphClient(lambda *, force_refresh=False: access, http=http)


def _send_one(client: GraphClient, message_id: str) -> None:
    """Create a draft and send it, as the Graph sender does for step 1."""
    draft = client.create_draft(
        subject="Hello",
        html_body="<p>Hi</p>",
        to_address=PROSPECT,
        internet_message_id=message_id,
        match_token=f"match-{message_id}",
    )
    client.send_draft(draft.id)


def test_sign_in_returns_the_chosen_account_and_a_refresh_token(http: TestClient) -> None:
    """The redirect carries code and state; the exchange returns that account's address."""
    verified = _sign_in(http, REP)

    assert verified.address == REP
    assert verified.refresh_token.startswith("synthetic-refresh-token-")
    assert "mail.send" in verified.scope.lower()


def test_a_sent_email_and_a_reply_travel_through_the_http_front(http: TestClient) -> None:
    """Draft, send, count it, deliver a reply and read it back by delta with re-hosted links."""
    client = _graph(http, _sign_in(http, REP).refresh_token)
    _send_one(client, "<m7-1@example.com>")
    assert http.get("/__test/sent", params={"mailbox": REP}).json() == {"count": 1}

    delivered = http.post(
        "/__test/reply", json={"mailbox": REP, "from_address": PROSPECT, "body": "Interested"}
    )
    assert delivered.status_code == 200
    page = client.delta_messages()

    assert [m.from_address for m in page.messages] == [PROSPECT]
    assert page.delta_link is not None
    # The cursor must point at the fake (not the real Microsoft) or the client would refuse it.
    assert page.delta_link.startswith(f"{graph_base_url()}/")
    assert client.delta_messages(page.delta_link).messages == ()


def test_two_accounts_keep_separate_mail_and_tokens(http: TestClient) -> None:
    """A reply to one account's email is invisible to the other account's delta and sent count."""
    first = _graph(http, _sign_in(http, REP).refresh_token)
    second = _graph(http, _sign_in(http, OTHER).refresh_token)
    _send_one(first, "<m7-2@example.com>")
    http.post("/__test/reply", json={"mailbox": REP, "from_address": PROSPECT, "body": "Yes"})

    assert len(first.delta_messages().messages) == 1
    assert second.delta_messages().messages == ()
    assert http.get("/__test/sent", params={"mailbox": OTHER}).json() == {"count": 0}


def test_a_reply_before_anything_was_sent_is_refused(http: TestClient) -> None:
    """The spec cannot deliver a reply to nothing: the control answers 409, not a server error."""
    http.post("/__test/sign-in-as", json={"mail": REP})

    answer = http.post(
        "/__test/reply", json={"mailbox": REP, "from_address": PROSPECT, "body": "Hello?"}
    )

    assert answer.status_code == 409


def test_authorize_without_a_chosen_account_is_refused(http: TestClient) -> None:
    """Signing in before `/__test/sign-in-as` fails loudly instead of picking someone."""
    answer = http.get(
        "/login/synthetic-tenant/oauth2/v2.0/authorize",
        params={"redirect_uri": "http://localhost:8000/cb", "state": "s"},
        follow_redirects=False,
    )

    assert answer.status_code == 409
