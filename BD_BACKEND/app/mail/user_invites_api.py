"""Admin user list, create-and-invite and resend-invite routes (A7). Thin handlers.

Needed because these three routes need mailboxes and email, which `core` may not import, so
they live here (like the AI assist route lives in `ai`) and share the /users prefix with
core.api; app.main mounts this router. All logic is in mail.user_invites. Every route is
admin only (MANAGE_USERS) and the service re-checks it.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.api import detail_response, user_http_error
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.core.schemas import CreateUserRequest, UserListItemResponse
from app.core.user_services import UserManagementError
from app.db import get_session
from app.mail import user_invites

router = APIRouter(prefix="/users", tags=["users"])

LOGIN_PATH = "/login"


def _login_url(settings: Settings) -> str:
    """The sign-in URL written into invite emails: the frontend origin plus /login."""
    return f"{settings.frontend_origin.rstrip('/')}{LOGIN_PATH}"


def _client_ip(request: Request) -> str | None:
    """The direct peer address for the audit log (same rule as login)."""
    return request.client.host if request.client else None


def _item(user: User, mailboxes: list[str]) -> UserListItemResponse:
    """One user as a list row: the shared detail plus the mailbox addresses they own."""
    return UserListItemResponse(**detail_response(user).model_dump(), mailboxes=mailboxes)


def _http_error(error: UserManagementError) -> HTTPException:
    """Map a user-management failure, including the invite-specific ones, to its HTTP error."""
    return user_http_error(error, user_invites.INVITE_ERROR_RESPONSES)


@router.get("", response_model=list[UserListItemResponse])
def list_users(
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
) -> list[UserListItemResponse]:
    """List all users with status and owned mailboxes, ordered by email (admin only)."""
    rows = user_invites.list_users_with_mailboxes(db, actor)
    return [_item(user, mailboxes) for user, mailboxes in rows]


@router.post("", response_model=UserListItemResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    body: CreateUserRequest,
    request: Request,
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UserListItemResponse:
    """Create a user with a generated temporary password and email the invite (admin only).

    Raises:
        HTTPException: 409 if the email is registered, or there is no sender (the admin has no
            active mailbox and SYSTEM_SENDER_EMAIL is unset).
    """
    try:
        user = user_invites.create_user_with_invite(
            db,
            actor,
            name=body.name,
            email=body.email,
            role=body.role,
            login_url=_login_url(settings),
            system_sender_email=settings.system_sender_email,
            ip_address=_client_ip(request),
        )
    except UserManagementError as error:
        raise _http_error(error) from None
    return _item(user, user_invites.mailbox_addresses_of(db, user))


@router.post("/{user_id}/resend-invite", response_model=UserListItemResponse)
def resend_invite(
    user_id: UUID,
    request: Request,
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UserListItemResponse:
    """Issue a new temporary password and email it; also the "Reset password" action (admin only).

    Raises:
        HTTPException: 404 if the user does not exist; 409 if it is the admin themselves, the
            user is deactivated, or there is no sender.
    """
    try:
        user = user_invites.resend_user_invite(
            db,
            actor,
            user_id,
            login_url=_login_url(settings),
            system_sender_email=settings.system_sender_email,
            ip_address=_client_ip(request),
        )
    except UserManagementError as error:
        raise _http_error(error) from None
    return _item(user, user_invites.mailbox_addresses_of(db, user))
