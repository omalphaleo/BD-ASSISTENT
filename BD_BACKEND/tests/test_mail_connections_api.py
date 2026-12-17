"""Tests of the Microsoft mailbox connection routes (M7-A7).

Needed to prove the routes are thin and safe: sign-in required, Managers refused, `POST /connect`
needs the CSRF token, the callback always redirects to the frontend `/mailboxes` page with a fixed
reason and never echoes input, disconnect is limited to the caller's own mailbox, and no response
carries a credential. Microsoft is replaced by a fake sign-in result, the job queue by a recorder
and the encryption key is synthetic; nothing touches the network.
"""

import uuid
from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.outreach import make_mailbox
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.mail import connections, oauth, token_crypto
from app.mail.connection_contracts import MailboxEventPayload
from app.mail.models import MailboxToken, OAuthState
from app.mail.oauth import VerifiedMailbox
from app.main import app as real_app
from app.outreach.models import Mailbox, MailboxConnectionStatus

BASE = "/mailbox-connections"
# Microsoft's redirect URI sits on its own router, outside the /mailbox-connections prefix.
CALLBACK_PATH = "/api/mail/oauth/callback"
ADDRESS = "api.user@example.com"
REFRESH_TOKEN = "synthetic-api-refresh-token"
MAILBOXES_PAGE = f"{get_settings().frontend_origin.rstrip('/')}/mailboxes"


@pytest.fixture(autouse=True)
def graph_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for MAIL_PROVIDER=graph: a synthetic key, the Microsoft settings, graph enabled."""
    crypto_settings = Settings.model_construct(
        mail_token_encryption_key=SecretStr(Fernet.generate_key().decode()),
        mail_token_encryption_key_version=1,
        mail_token_encryption_key_previous=None,
    )
    monkeypatch.setattr(token_crypto, "get_settings", lambda: crypto_settings)
    oauth_settings = Settings.model_construct(
        ms_client_id="synthetic-client-id",
        ms_client_secret=SecretStr("synthetic-client-secret"),
        ms_tenant_id="synthetic-tenant",
        ms_redirect_uri="https://bd.example.com/api/mail/oauth/callback",
    )
    monkeypatch.setattr(oauth, "get_settings", lambda: oauth_settings)
    monkeypatch.setattr(connections, "graph_enabled", lambda: True)

    def fake_sign_in(code: str, verifier: str, *, client: object = None) -> VerifiedMailbox:
        return VerifiedMailbox(ADDRESS, "synthetic-api-account", REFRESH_TOKEN, "Mail.Send")

    monkeypatch.setattr(connections.oauth, "complete_sign_in", fake_sign_in)


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[MailboxEventPayload]:
    """Stand in for the job queue: records each alert the service would queue, sends nothing."""
    events: list[MailboxEventPayload] = []
    monkeypatch.setattr(connections, "queue_mailbox_event", events.append)
    return events


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User, *, csrf: bool = True) -> TestClient:
    """A client signed in as the user through a real session cookie (with or without CSRF)."""
    client = CsrfTestClient(app) if csrf else TestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _state_from(url: str) -> str:
    """The `state` query value of an authorize URL."""
    return next(
        p.split("=", 1)[1] for p in url.split("?", 1)[1].split("&") if p.startswith("state=")
    )


def test_every_route_needs_a_signed_in_user(app: FastAPI) -> None:
    """No cookie: the GET routes answer 401; a POST is stopped even earlier by the CSRF check
    (403, the app-wide order), so it never reaches the service."""
    client = TestClient(app)
    assert client.get(BASE).status_code == 401
    assert client.get(CALLBACK_PATH).status_code == 401
    assert client.post(f"{BASE}/connect").status_code == 403
    assert client.post(f"{BASE}/{uuid.uuid4()}/disconnect").status_code == 403


def test_manager_is_refused_on_every_route(db_session: Session, app: FastAPI) -> None:
    """A Manager has no CONNECT_OWN_MAILBOX: 403 everywhere."""
    client = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    assert client.get(BASE).status_code == 403
    assert client.post(f"{BASE}/connect").status_code == 403
    assert client.get(CALLBACK_PATH).status_code == 403
    assert client.post(f"{BASE}/{uuid.uuid4()}/disconnect").status_code == 403


def test_connect_needs_the_csrf_token(db_session: Session, app: FastAPI) -> None:
    """POST /connect without X-CSRF-Token is refused before it can start a sign-in."""
    client = _client(db_session, app, make_user(db_session), csrf=False)

    assert client.post(f"{BASE}/connect").status_code == 403
    assert db_session.scalars(select(OAuthState)).first() is None


def test_connect_returns_the_microsoft_url(db_session: Session, app: FastAPI) -> None:
    """POST /connect answers with a Microsoft authorize URL carrying a state and S256 challenge."""
    client = _client(db_session, app, make_user(db_session))

    response = client.post(f"{BASE}/connect")

    assert response.status_code == 200
    url = response.json()["authorize_url"]
    assert url.startswith(
        "https://login.microsoftonline.com/synthetic-tenant/oauth2/v2.0/authorize"
    )
    assert "code_challenge_method=S256" in url and "state=" in url


def test_connect_is_refused_in_mock_mode(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MAIL_PROVIDER=mock: POST /connect answers 409 graph_not_enabled; the list still works."""
    monkeypatch.setattr(connections, "graph_enabled", lambda: False)
    client = _client(db_session, app, make_user(db_session))

    response = client.post(f"{BASE}/connect")

    assert response.status_code == 409 and response.json()["code"] == "graph_not_enabled"
    assert client.get(BASE).json() == {"items": []}


def test_full_flow_connect_callback_list_disconnect(
    db_session: Session, app: FastAPI, queued: list[MailboxEventPayload]
) -> None:
    """A Rep connects (pending), sees it in the list, then disconnects: token gone."""
    rep = make_user(db_session)
    client = _client(db_session, app, rep)
    state = _state_from(client.post(f"{BASE}/connect").json()["authorize_url"])

    callback = client.get(
        CALLBACK_PATH, params={"code": "c", "state": state}, follow_redirects=False
    )

    assert callback.status_code == 303
    assert callback.headers["location"] == f"{MAILBOXES_PAGE}?connected=1"
    (item,) = client.get(BASE).json()["items"]
    assert item["address"] == ADDRESS
    assert item["connection_status"] == "pending_approval" and item["needs_reconnect"] is False
    assert len(queued) == 1

    mailbox_id = item["mailbox_id"]
    response = client.post(f"{BASE}/{mailbox_id}/disconnect")
    assert response.status_code == 200
    assert response.json()["connection_status"] == "not_connected"
    token = db_session.scalar(select(MailboxToken).where(MailboxToken.mailbox_id == mailbox_id))
    assert token is None


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"error": "access_denied", "state": "x"}, "consent_denied"),
        ({"code": "c", "state": "never-issued"}, "state_invalid"),
        ({"code": "c"}, "state_invalid"),
    ],
)
def test_callback_failures_redirect_with_a_fixed_reason(
    db_session: Session, app: FastAPI, params: dict[str, str], reason: str
) -> None:
    """Every callback failure is a redirect to /mailboxes?error=<fixed reason>, never input."""
    client = _client(db_session, app, make_user(db_session))

    response = client.get(CALLBACK_PATH, params=params, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"{MAILBOXES_PAGE}?error={reason}"
    assert "never-issued" not in response.headers["location"]


def test_callback_for_an_address_owned_elsewhere_redirects_with_that_reason(
    db_session: Session, app: FastAPI, queued: list[MailboxEventPayload]
) -> None:
    """The address rules surface as ?error=mailbox_owned_elsewhere and nothing is stored."""
    make_mailbox(db_session, owner=make_user(db_session), address=ADDRESS)
    client = _client(db_session, app, make_user(db_session))
    state = _state_from(client.post(f"{BASE}/connect").json()["authorize_url"])

    response = client.get(
        CALLBACK_PATH, params={"code": "c", "state": state}, follow_redirects=False
    )

    assert response.headers["location"] == f"{MAILBOXES_PAGE}?error=mailbox_owned_elsewhere"
    assert db_session.scalars(select(MailboxToken)).first() is None
    assert queued == []


def test_disconnect_of_another_users_mailbox_is_404(db_session: Session, app: FastAPI) -> None:
    """Object-level check over HTTP: someone else's mailbox id answers 404 and stays connected."""
    other = make_mailbox(
        db_session,
        owner=make_user(db_session),
        connection_status=MailboxConnectionStatus.APPROVED,
    )
    client = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))

    response = client.post(f"{BASE}/{other.id}/disconnect")

    assert response.status_code == 404 and response.json()["code"] == "mailbox_not_found"
    assert db_session.get(Mailbox, other.id).connection_status == MailboxConnectionStatus.APPROVED


def test_list_shows_only_own_mailboxes_and_no_credentials(
    db_session: Session, app: FastAPI
) -> None:
    """The list holds the caller's mailboxes only and exposes no token or account fields."""
    rep = make_user(db_session)
    own = make_mailbox(db_session, owner=rep, connection_status=MailboxConnectionStatus.APPROVED)
    make_mailbox(db_session, owner=make_user(db_session))
    client = _client(db_session, app, rep)

    items = client.get(BASE).json()["items"]

    assert [i["mailbox_id"] for i in items] == [str(own.id)]
    assert items[0]["needs_reconnect"] is True  # approved but no token stored
    assert set(items[0]) == {
        "mailbox_id", "address", "display_name", "is_active", "connection_status",
        "connected_at", "status_note", "needs_reconnect", "is_primary",
    }  # fmt: skip
