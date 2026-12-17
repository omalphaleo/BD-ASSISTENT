"""A local HTTPS fake Microsoft for the M7 browser journey (M7-B9).

Needed because the Playwright journey runs the real backend in graph mode, and the backend talks
to Microsoft over HTTP (sign-in redirect in the browser; token, /me, draft, send and delta calls
from the server). `FakeMicrosoft` (A9) is an in-process httpx transport, so this file puts a thin
HTTPS front on it: one `FakeMicrosoft` per signed-in account (an Admin and a Rep each connect
their own mailbox), the authorize redirect, and a few `/__test/*` controls the spec uses to pick
who signs in next and to deliver a prospect's reply. Behaviour is A9's, unchanged, so this fake
cannot drift from what the contract tests use. Nothing here is used by the app or by `pytest`
(`test_e2e_fake_microsoft.py` tests this file).

Run it on the developer's machine, from `BD_BACKEND/` with the backend's Python environment:
    PYTHONPATH=. uv run python tests/e2e_fake_microsoft.py
It prints the certificate path. Start the backend and worker natively with MAIL_PROVIDER=graph,
MS_AUTHORITY_URL=https://localhost:9100/login, MS_GRAPH_BASE_URL=https://localhost:9100/graph/v1.0
and SSL_CERT_FILE=<that certificate>. See tests/e2e/m7-journey.spec.ts for the full set-up.
Synthetic data only.
"""

import datetime
import ipaddress
import os
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from graph_fake_server import VALID_CODE, FakeMicrosoft
from pydantic import BaseModel

PORT = int(os.environ.get("E2E_FAKE_MS_PORT", "9100"))
# https because the Mailboxes screen refuses any other sign-in address (B5); `localhost` because
# the fake and the backend both run on the developer's machine for this journey.
PUBLIC_URL = os.environ.get("E2E_FAKE_MS_PUBLIC_URL", f"https://localhost:{PORT}")
CERT_DIR = Path(os.environ.get("E2E_FAKE_MS_CERT_DIR", "/tmp/e2e-fake-microsoft"))  # noqa: S108
REAL_GRAPH = "https://graph.microsoft.com/v1.0"
REAL_AUTHORITY = "https://login.microsoftonline.com"
GRAPH_PREFIX = "/graph/v1.0"
LOGIN_PREFIX = "/login"

api = FastAPI(title="Fake Microsoft (M7 e2e)")
accounts: dict[str, FakeMicrosoft] = {}  # mailbox address -> its Microsoft
signing_in: dict[str, str | None] = {"mail": None}  # who the next authorize call signs in as


def _account(mail: str) -> FakeMicrosoft:
    """The fake Microsoft of one address, created on first use with its own ids and tokens."""
    key = mail.lower()
    if key not in accounts:
        fake = FakeMicrosoft(mail=key, account_id=str(uuid.uuid5(uuid.NAMESPACE_DNS, key)))
        number = len(accounts) + 1
        fake.refresh_token = f"synthetic-refresh-token-{number}-0"
        # Each fake numbers its access tokens from 1; start every account in its own range so a
        # bearer token identifies exactly one account.
        fake.tokens_issued = number * 1000
        accounts[key] = fake
    return accounts[key]


def _by_bearer(request: Request) -> FakeMicrosoft:
    """The account a Graph request belongs to, from its bearer token (any account if unknown)."""
    token = request.headers.get("Authorization", "").removeprefix("Bearer ")
    for fake in accounts.values():
        if token in fake._access_tokens:  # noqa: SLF001 - this file is a test double's front end
            return fake
    if not accounts:
        raise HTTPException(401, "no account has signed in")
    return next(iter(accounts.values()))  # its handler answers 401 for an unknown token


def _relay(fake: FakeMicrosoft, method: str, url: str, request: Request, body: bytes) -> Response:
    """Pass one request to the in-process fake under its real hostname, then re-host its links."""
    forwarded = httpx.Request(
        method,
        url,
        headers={"Authorization": request.headers.get("Authorization", "")},
        content=body,
    )
    if request.headers.get("content-type"):
        forwarded.headers["Content-Type"] = request.headers["content-type"]
    answer = fake.handle(forwarded)
    text = answer.text.replace(REAL_GRAPH, f"{PUBLIC_URL}{GRAPH_PREFIX}")
    headers = {k: v for k, v in answer.headers.items() if k.lower() == "retry-after"}
    return Response(
        text, status_code=answer.status_code, headers=headers, media_type="application/json"
    )


@api.get(LOGIN_PREFIX + "/{tenant}/oauth2/v2.0/authorize")
def authorize(request: Request) -> RedirectResponse:
    """The sign-in page: signs in as the account from `/__test/sign-in-as`, then redirects."""
    params = request.query_params
    mail = signing_in["mail"]
    if mail is None:
        raise HTTPException(409, "call POST /__test/sign-in-as first")
    _account(mail)
    separator = "&" if "?" in params["redirect_uri"] else "?"
    return RedirectResponse(
        f"{params['redirect_uri']}{separator}code={VALID_CODE}&state={params['state']}"
    )


@api.post(LOGIN_PREFIX + "/{tenant}/oauth2/v2.0/token")
async def token(tenant: str, request: Request) -> Response:
    """Token endpoint: a code goes to the account that just signed in, a refresh to its owner."""
    body = await request.body()
    form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
    if form.get("grant_type") == "authorization_code":
        mail = signing_in["mail"]
        fake = _account(mail) if mail else None
    else:
        fake = next(
            (f for f in accounts.values() if f.refresh_token == form.get("refresh_token")), None
        )
        fake = fake or next(iter(accounts.values()), None)
    if fake is None:
        return JSONResponse({"error": "invalid_grant"}, status_code=400)
    return _relay(fake, "POST", f"{REAL_AUTHORITY}/{tenant}/oauth2/v2.0/token", request, body)


@api.api_route(GRAPH_PREFIX + "/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE"])
async def graph(rest: str, request: Request) -> Response:
    """Every Graph call: relayed to the account whose access token it carries."""
    query = f"?{request.url.query}" if request.url.query else ""
    return _relay(
        _by_bearer(request),
        request.method,
        f"{REAL_GRAPH}/{rest}{query}",
        request,
        await request.body(),
    )


# --- Controls for the spec (not part of Microsoft's API) -----------------------------------------


class SignInAs(BaseModel):
    """Who signs in at the next authorize call."""

    mail: str


class DeliverReply(BaseModel):
    """A prospect's reply to the newest email the mailbox sent."""

    mailbox: str
    from_address: str
    body: str


@api.post("/__test/sign-in-as")
def sign_in_as(payload: SignInAs) -> dict[str, str]:
    """Choose the account the next sign-in uses (the address must equal the app's mailbox)."""
    _account(payload.mail)
    signing_in["mail"] = payload.mail.lower()
    return {"mail": payload.mail.lower()}


@api.post("/__test/reply")
def deliver_reply(payload: DeliverReply) -> dict[str, Any]:
    """Put a reply into the Inbox of `mailbox`, in the thread of its newest sent email."""
    fake = _account(payload.mailbox)
    sent = fake.messages_in("sentitems")
    if not sent:
        raise HTTPException(409, "nothing has been sent from this mailbox yet")
    reply = fake.deliver_reply(sent[-1], from_address=payload.from_address, body=payload.body)
    return {"id": reply["id"]}


@api.get("/__test/sent")
def sent(mailbox: str) -> dict[str, Any]:
    """How many emails the mailbox has sent (the spec polls this instead of reading Microsoft)."""
    fake = _account(mailbox)
    return {"count": len(fake.messages_in("sentitems"))}


@api.post("/__test/reset")
def reset() -> dict[str, bool]:
    """Forget every account and message (between journey runs)."""
    accounts.clear()
    signing_in["mail"] = None
    return {"ok": True}


@api.get("/__test/health")
def health() -> dict[str, bool]:
    """Liveness for the spec's start-up check."""
    return {"ok": True}


def ensure_certificate(directory: Path) -> tuple[Path, Path]:
    """Create (or reuse) a self-signed certificate for `localhost`; returns (cert, key) paths.

    Needed because the Mailboxes screen only follows an https sign-in address (B5), so the fake
    must speak TLS. The backend must trust this file (SSL_CERT_FILE=<cert>) and the browser
    context must ignore certificate errors; both are set up in the journey's instructions.
    """
    cert_path, key_path = directory / "cert.pem", directory / "key.pem"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path
    directory.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


if __name__ == "__main__":
    cert, key = ensure_certificate(CERT_DIR)
    print(f"Fake Microsoft on {PUBLIC_URL}; trust it with SSL_CERT_FILE={cert}", flush=True)
    uvicorn.run(
        api,
        host="127.0.0.1",
        port=PORT,
        ssl_certfile=str(cert),
        ssl_keyfile=str(key),
        log_level="warning",
    )
