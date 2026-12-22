"""Core routes: /health, the /auth routes (login, logout, me, change-password) and /users. Thin.

Needed so operators can tell whether the API and its database are up, users can sign in and
out and replace a temporary password (A7), and admins can manage users; app.main mounts the
combined router. All logic lives in
core.services and core.user_services. Every route declares its access here: public_route, or
require_permission (core.permissions).
"""

from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core import services, user_services
from app.core.cookies import clear_session_cookie, set_session_cookie
from app.core.csrf import csrf_token_for_session_token
from app.core.dependencies import get_current_session
from app.core.login_throttle import LoginThrottleLimits
from app.core.models import User
from app.core.permissions import Permission, public_route, require_permission
from app.core.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    SessionUserResponse,
    UpdateUserRequest,
    UserDetailResponse,
    UserResponse,
    ViewAccessRequest,
    ViewAccessResponse,
)
from app.core.services import AuthenticatedSession
from app.db import get_session

router = APIRouter()
auth_router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])

# One message for every login failure, so the response never says which part was wrong.
INVALID_CREDENTIALS_DETAIL = "Invalid email or password"
# Returned only when the temporary password was correct but has expired (A7, D7).
TEMP_PASSWORD_EXPIRED_DETAIL = (
    "Your temporary password has expired. Ask an admin to resend your invite."
)
# Fixed messages for change-password failures (400; not 401, which the frontend treats as
# "signed out").
WRONG_CURRENT_PASSWORD_DETAIL = "Current password is incorrect"
PASSWORD_UNCHANGED_DETAIL = "The new password must be different from the current password"

# Fixed client-facing messages for expected user-management failures (status, detail).
USER_ERROR_RESPONSES: dict[type[user_services.UserManagementError], tuple[int, str]] = {
    user_services.UserNotFoundError: (status.HTTP_404_NOT_FOUND, "User not found"),
    user_services.EmailAlreadyExistsError: (
        status.HTTP_409_CONFLICT,
        "A user with this email already exists.",
    ),
    user_services.SelfModificationError: (
        status.HTTP_409_CONFLICT,
        "You can't deactivate your own account or change your own role.",
    ),
    user_services.SelfViewAccessError: (
        status.HTTP_409_CONFLICT,
        "A user can't be given view access to their own work.",
    ),
    user_services.LastAdminError: (
        status.HTTP_409_CONFLICT,
        "This is the only active admin. Make another user an admin first.",
    ),
    user_services.SelfResetError: (
        status.HTTP_409_CONFLICT,
        "You can't reset your own password here. Use Change password instead.",
    ),
    user_services.InactiveTargetError: (
        status.HTTP_409_CONFLICT,
        "This user is deactivated. Reactivate them before re-sending the invite.",
    ),
}


def user_http_error(
    error: user_services.UserManagementError,
    extra_responses: dict[type[user_services.UserManagementError], tuple[int, str]] | None = None,
) -> HTTPException:
    """Translate an expected user-management failure into its fixed HTTP error.

    Args:
        error: The failure raised by a user-management service.
        extra_responses: More (status, message) pairs for errors owned by a higher module
            (mail.user_invites), so this table does not import them.
    """
    status_code, detail = {**USER_ERROR_RESPONSES, **(extra_responses or {})}[type(error)]
    return HTTPException(status_code, detail)


def detail_response(user: User) -> UserDetailResponse:
    """Build the API shape of a user, including the server-decided onboarding status.

    Never includes the password hash. Shared with mail.user_invites_api so every user response
    carries the same fields.
    """
    return UserDetailResponse(
        **UserResponse.model_validate(user).model_dump(),
        name=user.name,
        is_active=user.is_active,
        status=user_services.onboarding_status(user),
        temp_password_expires_at=user.temp_password_expires_at,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


@router.get("/health", tags=["core"], dependencies=[Depends(public_route)])
def health(session: Session = Depends(get_session)) -> JSONResponse:
    """Liveness plus a database check. 503 when the database is unreachable."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        # Report degraded status rather than a 500 so probes get a clear, stable body
        # and no internal error text or stack trace reaches the caller.
        return JSONResponse(
            status_code=503, content={"status": "degraded", "database": "unavailable"}
        )
    return JSONResponse(content={"status": "ok", "database": "ok"})


@auth_router.post(
    "/login", response_model=SessionUserResponse, dependencies=[Depends(public_route)]
)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SessionUserResponse:
    """Sign in with email and password; sets the session cookie and returns the CSRF token.

    Raises:
        HTTPException: 401 with one fixed body for any credential failure; no cookie is set.
    """
    # Cookie Max-Age and the session's expires_at must agree, so one lifetime feeds both.
    lifetime = timedelta(hours=settings.session_lifetime_hours)
    # The direct peer address. Trusted-proxy handling (X-Forwarded-For) is deferred to
    # deployment; trusting that header now would let clients forge the IP in the audit log.
    ip_address = request.client.host if request.client else None
    try:
        token, user = services.login(
            db,
            body.email,
            body.password,
            ip_address=ip_address,
            lifetime=lifetime,
            throttle_limits=LoginThrottleLimits.from_settings(settings),
        )
    except services.InvalidCredentialsError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_CREDENTIALS_DETAIL) from None
    except services.TemporaryPasswordExpiredError:
        # Only raised after the password verified (A7, D7), so this message leaks nothing.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, TEMP_PASSWORD_EXPIRED_DETAIL) from None
    set_session_cookie(response, token, settings)
    return SessionUserResponse(
        **UserResponse.model_validate(user).model_dump(),
        csrf_token=csrf_token_for_session_token(token),
    )


@auth_router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(public_route)]
)
def logout(
    db: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    request: Request,
) -> Response:
    """Sign out. Needs no authentication, so an expired session can still clear its cookie."""
    services.logout(db, request.cookies.get(settings.session_cookie_name))
    # Built explicitly: a returned Response replaces the injected one, so the Set-Cookie
    # header has to be placed on this 204 itself.
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response, settings)
    return response


@auth_router.get("/me", response_model=SessionUserResponse)
def me(
    current_user: Annotated[
        User,
        Depends(
            require_permission(Permission.VIEW_OWN_PROFILE, allow_pending_password_change=True)
        ),
    ],
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> SessionUserResponse:
    """Return the signed-in user and the session's CSRF token (the frontend calls this after
    a page reload to get the token back); 401 if nobody is signed in."""
    # The guard above only passes with a valid session cookie, so the cookie is present here.
    session_token = request.cookies[settings.session_cookie_name]
    return SessionUserResponse(
        **UserResponse.model_validate(current_user).model_dump(),
        csrf_token=csrf_token_for_session_token(session_token),
    )


def _client_ip(request: Request) -> str | None:
    """Return the direct peer address for the audit log (same rule as login)."""
    return request.client.host if request.client else None


@auth_router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: ChangePasswordRequest,
    request: Request,
    current_user: Annotated[
        User,
        Depends(
            # Open to a user with a pending first-login reset: it is how they end it (A7).
            require_permission(Permission.VIEW_OWN_PROFILE, allow_pending_password_change=True)
        ),
    ],
    auth: Annotated[AuthenticatedSession, Depends(get_current_session)],
    db: Annotated[Session, Depends(get_session)],
) -> Response:
    """Replace the signed-in user's password; their current session stays signed in.

    Raises:
        HTTPException: 400 if the current password is wrong or the new one is the same.
    """
    try:
        services.change_password(
            db,
            current_user,
            current_password=body.current_password,
            new_password=body.new_password,
            keep_session_id=auth.session.id,
            ip_address=_client_ip(request),
        )
    except services.WrongCurrentPasswordError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, WRONG_CURRENT_PASSWORD_DETAIL) from None
    except services.PasswordUnchangedError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, PASSWORD_UNCHANGED_DETAIL) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@users_router.get("/me", response_model=UserDetailResponse)
def my_profile(
    current_user: Annotated[User, Depends(require_permission(Permission.VIEW_OWN_PROFILE))],
) -> UserDetailResponse:
    """Return the signed-in user's own profile (every role may view itself)."""
    return detail_response(current_user)


# The admin user list, POST /users (create and invite) and POST /users/{id}/resend-invite need
# mailboxes and email, which core may not import, so those three routes live in
# app/mail/user_invites_api.py and share this router's prefix (ARCHITECTURE.md, A7).


@users_router.patch("/{user_id}", response_model=UserDetailResponse)
def update_user(
    user_id: UUID,
    body: UpdateUserRequest,
    request: Request,
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
) -> UserDetailResponse:
    """Change a user's name and/or role (admin only).

    Raises:
        HTTPException: 404 if the user does not exist; 409 if an admin safeguard applies.
    """
    try:
        user = user_services.update_user(
            db, actor, user_id, name=body.name, role=body.role, ip_address=_client_ip(request)
        )
    except user_services.UserManagementError as error:
        raise user_http_error(error) from None
    return detail_response(user)


@users_router.post("/{user_id}/deactivate", response_model=UserDetailResponse)
def deactivate_user(
    user_id: UUID,
    request: Request,
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
) -> UserDetailResponse:
    """Deactivate a user and end all their sessions (admin only).

    Raises:
        HTTPException: 404 if the user does not exist; 409 if an admin safeguard applies.
    """
    try:
        user = user_services.deactivate_user(db, actor, user_id, ip_address=_client_ip(request))
    except user_services.UserManagementError as error:
        raise user_http_error(error) from None
    return detail_response(user)


@users_router.post("/{user_id}/reactivate", response_model=UserDetailResponse)
def reactivate_user(
    user_id: UUID,
    request: Request,
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
) -> UserDetailResponse:
    """Reactivate a deactivated user (admin only); they must sign in again.

    Raises:
        HTTPException: 404 if the user does not exist.
    """
    try:
        user = user_services.reactivate_user(db, actor, user_id, ip_address=_client_ip(request))
    except user_services.UserManagementError as error:
        raise user_http_error(error) from None
    return detail_response(user)


@users_router.get("/view-access", response_model=list[ViewAccessResponse])
def list_view_access(
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
) -> list[ViewAccessResponse]:
    """List every read-only rep-to-rep view link (admin only)."""
    links = user_services.list_view_access(db, actor)
    return [ViewAccessResponse.model_validate(link) for link in links]


@users_router.put("/view-access", response_model=ViewAccessResponse)
def grant_view_access(
    body: ViewAccessRequest,
    request: Request,
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
) -> ViewAccessResponse:
    """Let one rep read another rep's campaigns, drafts and outbox (admin only, read-only).

    Raises:
        HTTPException: 404 if either user is missing or not a rep; 409 if both are the same.
    """
    try:
        link = user_services.grant_view_access(
            db,
            actor,
            viewer_id=body.viewer_id,
            target_id=body.target_id,
            ip_address=_client_ip(request),
        )
    except user_services.UserManagementError as error:
        raise user_http_error(error) from None
    return ViewAccessResponse.model_validate(link)


@users_router.delete(
    "/view-access", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def revoke_view_access(
    body: ViewAccessRequest,
    request: Request,
    actor: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))],
    db: Annotated[Session, Depends(get_session)],
) -> Response:
    """Remove a view link (admin only); removing a missing link is not an error."""
    user_services.revoke_view_access(
        db,
        actor,
        viewer_id=body.viewer_id,
        target_id=body.target_id,
        ip_address=_client_ip(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


router.include_router(auth_router)
router.include_router(users_router)
