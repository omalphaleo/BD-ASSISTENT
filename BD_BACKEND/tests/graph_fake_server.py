"""A stateful fake Microsoft (token endpoint, Graph mail) for the M7-A9 test files.

Needed because the A9 contract, failure and flow tests must run the real GraphClient, token layer,
OAuth exchange, sender and delta source against something that behaves like Microsoft: drafts become
sent mail, replies arrive in an Inbox with delta links, tokens expire and consent can be revoked.
`FakeMicrosoft` is an httpx.MockTransport with in-memory mailbox state plus fault injection (401,
429 with Retry-After, 5xx, timeouts, a timeout after the effect happened); the `microsoft` fixture
switches graph mode on through the real settings and points every Graph entry point at it. Nothing
touches the network, every id, address and token is synthetic (earlier tasks' `tests/fixtures/graph`
files document the real shapes this fake imitates).
"""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from factories.core import make_setting
from factories.outreach import freeze_clock_at, make_startable_campaign, start_campaign_at
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import EmailDraft
from app.config import get_settings
from app.content.models import EmailStructureStep
from app.core import clock
from app.leads.models import PersonEmail
from app.mail import graph_client, graph_invites, graph_tokens, oauth, senders, source
from app.mail.connection_contracts import graph_enabled
from app.mail.graph_tokens import client_for_mailbox as real_client_for_mailbox
from app.mail.token_store import save_refresh_token
from app.outreach.models import Mailbox, MailboxConnectionStatus, OutreachMessage
from app.outreach.scheduler import scheduler_tick
from app.outreach.settings import TEST_RECIPIENTS_KEY

# The one authorization code the fake token endpoint accepts for the connect flow.
VALID_CODE = "synthetic-code"
# The refresh token a fresh FakeMicrosoft honours; `store_connection_token` saves the same value.
INITIAL_REFRESH_TOKEN = "synthetic-refresh-token-0"
ACCOUNT_MAIL = "rep.synthetic@example.com"
ACCOUNT_ID = "00000000-0000-0000-0000-0000000000a9"
GRAPH_SCOPE = (
    "https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send "
    "https://graph.microsoft.com/User.Read openid profile email"
)
TOKEN_HOST = "login.microsoftonline.com"
# Message fields that belong to the fake, not to Microsoft's JSON: never sent to the client.
_PRIVATE_KEYS = ("_folder", "_attachments")

Route = str


@dataclass
class Fault:
    """One injected failure for the next request(s) of a route.

    Attributes:
        status: The HTTP status to answer with, or None for a timeout.
        retry_after: A `Retry-After` header value (seconds), if any.
        code: Graph's `error.code` for the body (or the OAuth `error` on the token route).
        after_effect: True to let the request take effect first and still fail (a timeout or a
            5xx after Microsoft accepted a send: the crash window of spike 03).
    """

    status: int | None
    retry_after: str | None = None
    code: str | None = None
    after_effect: bool = False


class FakeMicrosoft:
    """In-memory Microsoft: one signed-in account, its mailbox, and the OAuth token endpoint.

    Route names used for fault injection and call counting: `token`, `me`, `create_draft`,
    `create_reply`, `attachment`, `send_draft`, `send_mail`, `get_message`, `sent_items`, `delta`.
    """

    def __init__(self, *, mail: str = ACCOUNT_MAIL, account_id: str = ACCOUNT_ID) -> None:
        self.mail = mail
        self.account_id = account_id
        self.refresh_token = INITIAL_REFRESH_TOKEN
        self.rotate_refresh_tokens = False
        self.revoked = False
        self.delta_expired = False
        # When set, Microsoft assigns this Message-ID to a message on send (a case A4 handles).
        self.rewrite_message_id: Callable[[str], str] | None = None
        self.calls: list[Route] = []
        self.tokens_issued = 0
        self._access_tokens: set[str] = set()
        self._faults: dict[Route, list[Fault]] = {}
        self._messages: dict[str, dict[str, Any]] = {}
        self._inbox_log: list[str] = []
        self._counter = 0

    # --- test controls ---------------------------------------------------------------------

    def http(self) -> httpx.Client:
        """An HTTP client whose every request is answered by this fake."""
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def fail(
        self,
        route: Route,
        status: int,
        *,
        times: int = 1,
        retry_after: str | None = None,
        code: str | None = None,
        after_effect: bool = False,
    ) -> None:
        """Make the next `times` requests of a route answer with this error status."""
        fault = Fault(status, retry_after, code, after_effect)
        self._faults.setdefault(route, []).extend([fault] * times)

    def time_out(self, route: Route, *, times: int = 1, after_effect: bool = False) -> None:
        """Make the next `times` requests of a route time out (optionally after taking effect)."""
        self._faults.setdefault(route, []).extend([Fault(None, after_effect=after_effect)] * times)

    def revoke_consent(self) -> None:
        """Microsoft stops honouring the refresh token (`invalid_grant`), as after a revoke."""
        self.revoked = True

    def expire_access_tokens(self) -> None:
        """Every access token handed out so far stops working (the client must refresh)."""
        self._access_tokens.clear()

    def count(self, route: Route) -> int:
        """How many requests the route received (faulted ones included)."""
        return self.calls.count(route)

    def messages_in(self, folder: str) -> list[dict[str, Any]]:
        """The stored messages of a folder (`drafts`, `sentitems`, `inbox`), oldest first."""
        return [m for m in self._messages.values() if m["_folder"] == folder]

    def deliver_reply(
        self, to_message: dict[str, Any], *, from_address: str, body: str, subject: str = ""
    ) -> dict[str, Any]:
        """Put a prospect's reply to a sent message into the Inbox, with real thread headers."""
        parent_id = to_message["internetMessageId"]
        return self._add_inbox(
            from_address=from_address,
            subject=subject or f"Re: {to_message['subject']}",
            body=body,
            conversation_id=to_message["conversationId"],
            headers=[
                {"name": "In-Reply-To", "value": parent_id},
                {"name": "References", "value": parent_id},
            ],
        )

    def deliver_mail(self, *, from_address: str, subject: str, body: str) -> dict[str, Any]:
        """Put unrelated mail (a newsletter) into the Inbox."""
        return self._add_inbox(
            from_address=from_address,
            subject=subject,
            body=body,
            conversation_id=self._next("conv"),
            headers=[],
        )

    # --- the transport -----------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one request: pop an injected fault, else serve the route."""
        route = self._route(request)
        self.calls.append(route)
        faults = self._faults.get(route, [])
        fault = faults.pop(0) if faults else None
        if fault is not None and not fault.after_effect:
            return self._raise_fault(request, fault)
        response = self._serve(route, request)
        if fault is not None:
            return self._raise_fault(request, fault)
        return response

    @staticmethod
    def _raise_fault(request: httpx.Request, fault: Fault) -> httpx.Response:
        """Time out, or answer with the faulted status in Microsoft's error shape."""
        if fault.status is None:
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        headers = {"Retry-After": fault.retry_after} if fault.retry_after else {}
        if request.url.host == TOKEN_HOST:
            body: dict[str, Any] = {"error": fault.code or "server_error"}
        else:
            body = {"error": {"code": fault.code or "SyntheticFault", "message": "synthetic"}}
        return httpx.Response(fault.status, json=body, headers=headers)

    @staticmethod
    def _route(request: httpx.Request) -> Route:
        """Name the route a request belongs to (an unknown one fails the test loudly)."""
        path, method = request.url.path, request.method
        if request.url.host == TOKEN_HOST:
            return "token"
        if path == "/v1.0/me":
            return "me"
        if path == "/v1.0/me/sendMail":
            return "send_mail"
        if path == "/v1.0/me/mailFolders/sentitems/messages":
            return "sent_items"
        if path == "/v1.0/me/mailFolders/inbox/messages/delta":
            return "delta"
        if path == "/v1.0/me/messages" and method == "POST":
            return "create_draft"
        if path.endswith("/createReply"):
            return "create_reply"
        if path.endswith("/attachments"):
            return "attachment"
        if path.endswith("/send"):
            return "send_draft"
        if re.fullmatch(r"/v1\.0/me/messages/[^/]+", path) and method == "GET":
            return "get_message"
        raise AssertionError(f"FakeMicrosoft has no route for {method} {request.url}")

    def _serve(self, route: Route, request: httpx.Request) -> httpx.Response:
        """Run the route's handler; Graph routes first check the bearer token."""
        if route == "token":
            return self._token(request)
        header = request.headers.get("Authorization", "")
        if header.removeprefix("Bearer ") not in self._access_tokens:
            return httpx.Response(
                401, json={"error": {"code": "InvalidAuthenticationToken", "message": "x"}}
            )
        handler: Callable[[httpx.Request], httpx.Response] = getattr(self, f"_do_{route}")
        return handler(request)

    # --- token endpoint ------------------------------------------------------------------------

    def _new_access_token(self) -> str:
        """Issue a fresh access token and remember it as valid."""
        self.tokens_issued += 1
        token = f"synthetic-access-token-{self.tokens_issued}"
        self._access_tokens.add(token)
        return token

    def _token(self, request: httpx.Request) -> httpx.Response:
        """The OAuth token endpoint: authorization-code exchange and refresh-token grant."""
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        grant = form.get("grant_type")
        if grant == "authorization_code":
            if form.get("code") != VALID_CODE or not form.get("code_verifier"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            body: dict[str, Any] = {"refresh_token": self.refresh_token}
        elif grant == "refresh_token":
            if self.revoked or form.get("refresh_token") != self.refresh_token:
                return httpx.Response(400, json={"error": "invalid_grant"})
            body = {}
            if self.rotate_refresh_tokens:
                self.refresh_token = f"synthetic-refresh-token-{self.tokens_issued + 1}"
                body["refresh_token"] = self.refresh_token
        else:
            return httpx.Response(400, json={"error": "unsupported_grant_type"})
        body.update(
            token_type="Bearer",
            scope=GRAPH_SCOPE,
            expires_in=3599,
            access_token=self._new_access_token(),
        )
        return httpx.Response(200, json=body)

    def _do_me(self, request: httpx.Request) -> httpx.Response:
        """`/me`: the signed-in account's id and address."""
        return httpx.Response(200, json={"id": self.account_id, "mail": self.mail})

    # --- mail ----------------------------------------------------------------------------------

    def _next(self, prefix: str) -> str:
        """A unique synthetic id."""
        self._counter += 1
        return f"{prefix}-{self._counter}"

    def _store(self, folder: str, **fields: Any) -> dict[str, Any]:
        """Create a stored message (Graph JSON plus the private folder key)."""
        message = {
            "id": self._next("AAMk"),
            "isDraft": folder == "drafts",
            "sentDateTime": None,
            "receivedDateTime": None,
            "toRecipients": [],
            "internetMessageHeaders": [],
            "_folder": folder,
            "_attachments": [],
            **fields,
        }
        self._messages[message["id"]] = message
        return message

    def _add_inbox(
        self,
        *,
        from_address: str,
        subject: str,
        body: str,
        conversation_id: str,
        headers: list[dict[str, str]],
    ) -> dict[str, Any]:
        """Append one received message to the Inbox and to the delta log."""
        message = self._store(
            "inbox",
            internetMessageId=f"<{self._next('inbound')}@prospect.example>",
            conversationId=conversation_id,
            subject=subject,
            body={"contentType": "text", "content": body},
            **{"from": {"emailAddress": {"address": from_address}}},
        )
        message["receivedDateTime"] = clock.now().astimezone(UTC).isoformat()
        message["internetMessageHeaders"] = headers
        self._inbox_log.append(message["id"])
        return message

    @staticmethod
    def _public(message: dict[str, Any]) -> dict[str, Any]:
        """The message as Microsoft would show it (private keys removed)."""
        return {k: v for k, v in message.items() if k not in _PRIVATE_KEYS}

    def _own_sender(self) -> dict[str, Any]:
        """The `from` object of mail sent by the signed-in account."""
        return {"emailAddress": {"address": self.mail}}

    def _do_create_draft(self, request: httpx.Request) -> httpx.Response:
        """`POST /me/messages`: a new-conversation draft that keeps our Message-ID and headers."""
        body = json.loads(request.content)
        message = self._store(
            "drafts",
            internetMessageId=body["internetMessageId"],
            conversationId=self._next("conv"),
            subject=body["subject"],
            body=body["body"],
            toRecipients=body["toRecipients"],
            **{"from": self._own_sender()},
        )
        message["internetMessageHeaders"] = body.get("internetMessageHeaders", [])
        return httpx.Response(201, json=self._public(message))

    def _do_create_reply(self, request: httpx.Request) -> httpx.Response:
        """`POST /me/messages/{id}/createReply`: a reply draft in the parent's conversation."""
        parent = self._messages.get(request.url.path.split("/")[-2])
        if parent is None:
            return _not_found()
        body = json.loads(request.content)["message"]
        subject = parent["subject"]
        message = self._store(
            "drafts",
            internetMessageId=body["internetMessageId"],
            conversationId=parent["conversationId"],
            subject=subject if subject.lower().startswith("re:") else f"Re: {subject}",
            body=body["body"],
            toRecipients=body.get("toRecipients", []),
            **{"from": self._own_sender()},
        )
        message["internetMessageHeaders"] = [
            {"name": "In-Reply-To", "value": parent["internetMessageId"]},
            {"name": "References", "value": parent["internetMessageId"]},
            *body.get("internetMessageHeaders", []),
        ]
        return httpx.Response(201, json=self._public(message))

    def _do_attachment(self, request: httpx.Request) -> httpx.Response:
        """`POST /me/messages/{id}/attachments`: remember the file name on the draft."""
        draft = self._messages.get(request.url.path.split("/")[-2])
        if draft is None or not draft["isDraft"]:
            return _not_found()
        draft["_attachments"].append(json.loads(request.content)["name"])
        return httpx.Response(201, json={"id": self._next("att")})

    def _do_send_draft(self, request: httpx.Request) -> httpx.Response:
        """`POST /me/messages/{id}/send`: the draft becomes sent mail in Sent Items (id kept)."""
        draft = self._messages.get(request.url.path.split("/")[-2])
        if draft is None or not draft["isDraft"]:
            return _not_found()
        draft.update(isDraft=False, _folder="sentitems")
        draft["sentDateTime"] = clock.now().astimezone(UTC).isoformat()
        if self.rewrite_message_id is not None:
            draft["internetMessageId"] = self.rewrite_message_id(draft["internetMessageId"])
        return httpx.Response(202)

    def _do_send_mail(self, request: httpx.Request) -> httpx.Response:
        """`POST /me/sendMail`: one message straight into Sent Items with Microsoft's own id."""
        body = json.loads(request.content)["message"]
        message = self._store(
            "sentitems",
            internetMessageId=f"<{self._next('graph-assigned')}@fake.example>",
            conversationId=self._next("conv"),
            subject=body["subject"],
            body=body["body"],
            toRecipients=body["toRecipients"],
            **{"from": self._own_sender()},
        )
        message["sentDateTime"] = clock.now().astimezone(UTC).isoformat()
        return httpx.Response(202)

    def _do_get_message(self, request: httpx.Request) -> httpx.Response:
        """`GET /me/messages/{id}`: the message, or 404."""
        message = self._messages.get(request.url.path.rsplit("/", 1)[-1])
        return _not_found() if message is None else httpx.Response(200, json=self._public(message))

    def _do_sent_items(self, request: httpx.Request) -> httpx.Response:
        """`GET .../sentitems/messages?$filter=internetMessageId eq '...'`."""
        match = re.search(r"internetMessageId eq '(.*)'", request.url.params.get("$filter", ""))
        wanted = match.group(1).replace("''", "'") if match else None
        found = [
            self._public(m)
            for m in self.messages_in("sentitems")
            if wanted is None or m["internetMessageId"] == wanted
        ]
        return httpx.Response(200, json={"value": found})

    def _do_delta(self, request: httpx.Request) -> httpx.Response:
        """`GET .../inbox/messages/delta`: one page; a `$deltatoken` resumes after that many."""
        token = request.url.params.get("$deltatoken")
        if token is not None and self.delta_expired:
            return httpx.Response(
                410, json={"error": {"code": "SyncStateNotFound", "message": "x"}}
            )
        start = int(token) if token is not None else 0
        since = _filter_time(request.url.params.get("$filter"))
        found = [
            self._public(self._messages[message_id])
            for message_id in self._inbox_log[start:]
            if since is None
            or datetime.fromisoformat(self._messages[message_id]["receivedDateTime"]) >= since
        ]
        link = (
            "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta"
            f"?$deltatoken={len(self._inbox_log)}"
        )
        return httpx.Response(200, json={"value": found, "@odata.deltaLink": link})


def _not_found() -> httpx.Response:
    """Graph's 404 for a missing message."""
    return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound", "message": "x"}})


def _filter_time(expression: str | None) -> datetime | None:
    """The time of a `receivedDateTime ge <time>` filter, if the request carries one."""
    match = re.search(r"receivedDateTime ge (\S+)", expression or "")
    return datetime.fromisoformat(match.group(1).replace("Z", "+00:00")) if match else None


def new_synthetic_key() -> str:
    """A throwaway Fernet key for token encryption in tests."""
    return Fernet.generate_key().decode()


@pytest.fixture(name="microsoft")
def microsoft_fixture(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> Iterator[FakeMicrosoft]:
    """Graph mode on through the real settings, with every Graph entry point on a FakeMicrosoft.

    Sets MAIL_PROVIDER=graph and the Microsoft and encryption settings in the environment (so the
    real config validation runs), clears the access-token cache, and routes the token layer, the
    sender, the mail source, the invite sender and the OAuth sign-in to the fake's HTTP client. The
    token layer reads refresh tokens through the test transaction, so nothing outlives the test.
    """
    fake = FakeMicrosoft()
    for name, value in {
        "MAIL_PROVIDER": "graph",
        "MS_CLIENT_ID": "synthetic-client-id",
        "MS_CLIENT_SECRET": "synthetic-client-secret",
        "MS_TENANT_ID": "synthetic-tenant",
        "MS_REDIRECT_URI": "https://bd.example.com/api/mail/oauth/callback",
        "MAIL_TOKEN_ENCRYPTION_KEY": new_synthetic_key(),
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    graph_tokens._cache.clear()
    http = fake.http()

    def test_session() -> Session:
        # A session on the test connection: its commits stay inside the rolled-back test.
        return Session(bind=db_session.get_bind(), join_transaction_mode="create_savepoint")

    real_get_access_token = graph_tokens.get_access_token
    monkeypatch.setattr(
        graph_tokens,
        "get_access_token",
        partial(
            real_get_access_token,
            refresh=lambda token: graph_client.request_access_token(token, client=http),
            session_factory=test_session,
        ),
    )
    factory = partial(real_client_for_mailbox, http=http)
    for module in (senders, source, graph_invites):
        monkeypatch.setattr(module, "client_for_mailbox", factory)
    real_sign_in = oauth.complete_sign_in
    monkeypatch.setattr(
        oauth,
        "complete_sign_in",
        lambda code, verifier, *, client=None: real_sign_in(code, verifier, client=http),
    )
    yield fake
    graph_tokens._cache.clear()
    get_settings.cache_clear()


# Wednesday 9 December 2026, 10:00 in Kolkata: inside the sending window.
WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)


def start_running_campaign(
    db: Session, *, approved: bool = True, allowed: bool = True
) -> tuple[dict[EmailStructureStep, OutreachMessage], Mailbox]:
    """A running one-lead campaign with step 1 scheduled, and its mailbox.

    The clock is frozen inside the sending window (the autouse fixture below undoes it after the
    test). `approved` marks the mailbox approved and `allowed` puts the recipient on the admin's
    test list (D-081), the two gates GraphSender checks; pass False to test a refusal.
    """
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db)
    # Starting a campaign is itself gated (B1) in graph mode, so the mailbox is approved first and
    # moved to the requested status after the queue exists (a revoke or reject after the start).
    owned = db.scalars(select(Mailbox).where(Mailbox.owner_id == campaign.owner_id)).one()
    owned.connection_status = MailboxConnectionStatus.APPROVED
    db.flush()
    start_campaign_at(db, campaign, WEDNESDAY_10)
    scheduler_tick(db)
    rows = {
        db.get(EmailDraft, m.draft_id).step: m
        for m in db.scalars(
            select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
        )
    }
    first = rows[EmailStructureStep.FIRST_EMAIL]
    mailbox = db.get(Mailbox, first.mailbox_id)
    assert mailbox is not None
    if not approved:
        mailbox.connection_status = MailboxConnectionStatus.PENDING_APPROVAL
    if allowed:
        address = db.get(PersonEmail, first.person_email_id)
        assert address is not None
        make_setting(db, key=TEST_RECIPIENTS_KEY, value=[address.address.lower()], version=1)
    if graph_enabled():
        store_connection_token(db, mailbox)
    db.flush()
    return rows, mailbox


def store_connection_token(db: Session, mailbox: Mailbox) -> None:
    """Store the refresh token a completed sign-in would have saved (encrypted)."""
    scope = "Mail.Send Mail.ReadWrite User.Read"
    save_refresh_token(db, mailbox.id, INITIAL_REFRESH_TOKEN, scope)


@pytest.fixture(name="real_clock_afterwards", autouse=True)
def real_clock_afterwards_fixture() -> Iterator[None]:
    """Give the next test the real clock back (`freeze_clock_at` shifts it for the process)."""
    yield
    clock.reset_offset()
