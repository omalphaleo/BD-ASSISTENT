"""Microsoft mailbox connection routes: connect, callback, disconnect, own status (M7-A7).

Needed so a Rep or Admin can link their own Outlook mailbox from the Mailboxes screen (M7-B5) and
remove it again. Every route needs `CONNECT_OWN_MAILBOX` and the service re-checks it; handlers are
thin wrappers over `mail/connections.py`. `POST /connect` (CSRF-protected) returns the Microsoft
sign-in URL; `GET /api/mail/oauth/callback` (its own router, `callback_router`) is the redirect
URI registered in Azure and always answers with a redirect to the frontend `/mailboxes` page
carrying `?connected=1` or `?error=<reason>` (M7-D11).
Errors are fixed-message answers or fixed reasons that never echo input.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.dependencies import get_current_session
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.core.services import AuthenticatedSession
from app.db import get_session
from app.mail import connections
from app.mail.connections import ConnectionFlowError, OwnConnection
from app.mail.oauth_state import OAuthFlowError
from app.outreach.models import MailboxConnectionStatus

router = APIRouter(prefix="/mailbox-connections", tags=["mailbox-connections"])
# Microsoft's redirect URI lives on its own router so its public path (MS_REDIRECT_URI and the
# Entra registration) is independent of the /mailbox-connections prefix of the other routes.
callback_router = APIRouter(prefix="/api/mail/oauth", tags=["mailbox-connections"])

NOT_FOUND = 404
CONFLICT = 409
UNAVAILABLE = 503

# The page the callback sends the browser back to (M7-D11).
MAILBOXES_PATH = "/mailboxes"

Db = Annotated[Session, Depends(get_session)]
MailboxOwner = Annotated[User, Depends(require_permission(Permission.CONNECT_OWN_MAILBOX))]
# The same cookie that passed the permission check; needed for its session id (state binding).
LoginSession = Annotated[AuthenticatedSession, Depends(get_current_session)]


class ConnectionProblemResponse(BaseModel):
    """A refused action: a fixed message and a machine-readable code, never the input."""

    detail: str
    code: str


class ConnectStartResponse(BaseModel):
    """Where to send the browser to sign in at Microsoft."""

    authorize_url: str


class OwnConnectionResponse(BaseModel):
    """One of the caller's mailboxes and its connection state. Never holds credentials."""

    model_config = ConfigDict(from_attributes=True)

    mailbox_id: uuid.UUID
    address: str
    display_name: str | None
    is_active: bool
    connection_status: MailboxConnectionStatus
    connected_at: datetime | None
    status_note: str | None
    needs_reconnect: bool
    # True for the owner's chosen main mailbox: staff emails (approval requests) leave from it.
    is_primary: bool


class OwnConnectionListResponse(BaseModel):
    """The caller's own mailboxes, oldest first."""

    items: list[OwnConnectionResponse]


CONNECT_RESPONSES: dict[int | str, dict[str, Any]] = {
    CONFLICT: {
        "model": ConnectionProblemResponse,
        "description": "MAIL_PROVIDER is mock, so mailboxes cannot be connected.",
    },
    UNAVAILABLE: {
        "model": ConnectionProblemResponse,
        "description": "No token encryption key is configured.",
    },
}
DISCONNECT_RESPONSES: dict[int | str, dict[str, Any]] = {
    NOT_FOUND: {
        "model": ConnectionProblemResponse,
        "description": "No mailbox of the caller has that id.",
    },
}


def _problem(status: int, code: str, detail: str) -> JSONResponse:
    """A fixed-message error body; it never carries input."""
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _item(connection: OwnConnection) -> OwnConnectionResponse:
    """Map a mailbox and its reconnect flag to the response model."""
    mailbox = connection.mailbox
    return OwnConnectionResponse(
        mailbox_id=mailbox.id,
        address=mailbox.address,
        display_name=mailbox.display_name,
        is_active=mailbox.is_active,
        connection_status=mailbox.connection_status,
        connected_at=mailbox.connected_at,
        status_note=mailbox.status_note,
        needs_reconnect=connection.needs_reconnect,
        is_primary=mailbox.is_primary,
    )


def _frontend_redirect(query: str) -> RedirectResponse:
    """Redirect the browser to the Mailboxes page. `query` is built only from fixed reasons."""
    origin = get_settings().frontend_origin.rstrip("/")
    return RedirectResponse(f"{origin}{MAILBOXES_PATH}?{query}", status_code=303)


@router.get("", response_model=OwnConnectionListResponse)
def list_own_connections(owner: MailboxOwner, db: Db) -> OwnConnectionListResponse:
    """The caller's own mailboxes with status and the derived `needs_reconnect` flag."""
    items = connections.list_own_connections(db, owner)
    return OwnConnectionListResponse(items=[_item(item) for item in items])


@router.post("/connect", response_model=ConnectStartResponse, responses=CONNECT_RESPONSES)
def connect(owner: MailboxOwner, login: LoginSession, db: Db) -> Any:
    """Start a Microsoft sign-in and return its URL; the browser then navigates there."""
    try:
        url = connections.begin_connect(db, owner, login.session.id)
    except connections.GraphNotEnabledError:
        return _problem(CONFLICT, "graph_not_enabled", "Microsoft mail is not enabled")
    except connections.TokenStorageError:
        return _problem(UNAVAILABLE, "token_storage_failed", "Mailbox connections are unavailable")
    return ConnectStartResponse(authorize_url=url)


@callback_router.get("/callback", response_class=RedirectResponse, status_code=303)
def callback(
    request: Request,
    owner: MailboxOwner,
    login: LoginSession,
    db: Db,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Microsoft's redirect URI: finish the sign-in, then send the browser to /mailboxes.

    Never shows an error page: every failure becomes `?error=<fixed reason>`.
    """
    try:
        connections.complete_connect(
            db,
            owner,
            login.session.id,
            code=code,
            state=state,
            error=error,
            ip_address=_client_ip(request),
        )
    except (OAuthFlowError, ConnectionFlowError) as exc:
        db.rollback()
        return _frontend_redirect(f"error={exc.reason}")
    return _frontend_redirect("connected=1")


@router.post(
    "/{mailbox_id}/disconnect",
    response_model=OwnConnectionResponse,
    responses=DISCONNECT_RESPONSES,
)
def disconnect(mailbox_id: uuid.UUID, request: Request, owner: MailboxOwner, db: Db) -> Any:
    """Remove the Microsoft connection of one of the caller's own mailboxes."""
    try:
        mailbox = connections.disconnect(db, owner, mailbox_id, ip_address=_client_ip(request))
    except connections.MailboxNotFoundError:
        return _problem(NOT_FOUND, "mailbox_not_found", "Mailbox not found")
    return _item(OwnConnection(mailbox=mailbox, needs_reconnect=False))


@router.post(
    "/{mailbox_id}/make-primary",
    response_model=OwnConnectionResponse,
    responses={
        **DISCONNECT_RESPONSES,
        CONFLICT: {
            "model": ConnectionProblemResponse,
            "description": "The mailbox is switched off or not connected.",
        },
    },
)
def make_primary(mailbox_id: uuid.UUID, request: Request, owner: MailboxOwner, db: Db) -> Any:
    """Make one of the caller's connected mailboxes the primary one (staff mail leaves from it)."""
    try:
        mailbox = connections.set_primary(db, owner, mailbox_id, ip_address=_client_ip(request))
    except connections.MailboxNotFoundError:
        return _problem(NOT_FOUND, "mailbox_not_found", "Mailbox not found")
    except connections.MailboxNotConnectedError:
        return _problem(CONFLICT, "mailbox_not_connected", "The mailbox is not connected")
    # Re-read so `needs_reconnect` is the same value the list shows.
    own = next(c for c in connections.list_own_connections(db, owner) if c.mailbox.id == mailbox.id)
    return _item(own)
