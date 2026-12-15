"""Pydantic schemas for the auth and user APIs: requests, user responses and the error body.

Needed so the API boundary validates input strictly and never serializes the User ORM
object (which holds the password hash); the /auth and /users routes use the request and
user schemas, and the OpenAPI schema uses ErrorResponse to document the 401 and 403 bodies.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.models import UserRole
from app.core.services import EMAIL_MAX_LENGTH

# Matches the practical upper bound on what the Argon2 hasher should be asked to process.
PASSWORD_MAX_LENGTH = 1024
# Shortest initial password an admin may set for a new user. Login does not enforce it, so
# older or seeded accounts with shorter passwords can still sign in.
PASSWORD_MIN_LENGTH = 12
# Longest display name; mirrors users.name String(255).
USER_NAME_MAX_LENGTH = 255

# A person's display name as submitted: trimmed, 1 to 255 characters (A7, D3).
UserNameField = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=USER_NAME_MAX_LENGTH)
]
# Where a user stands in onboarding, shown as the Status column of the admin user list.
OnboardingStatus = Literal["active", "pending", "expired", "inactive"]


class LoginRequest(BaseModel):
    """Body of POST /auth/login. Unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")

    email: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=EMAIL_MAX_LENGTH)
    ]
    # Deliberately not stripped or altered: leading/trailing spaces are part of a password.
    password: Annotated[str, Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)]

    @field_validator("email")
    @classmethod
    def _email_has_at_sign(cls, value: str) -> str:
        """Require an "@"; full address validation is not needed to look a user up.

        Raises:
            ValueError: If the email contains no "@".
        """
        if "@" not in value:
            raise ValueError("email must contain '@'")
        return value


class UserResponse(BaseModel):
    """The signed-in user as returned by the API: no password hash, no timestamps."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: UUID
    email: str
    role: UserRole
    # A7: true while the user must replace an emailed temporary password; the frontend then
    # sends them to /change-password (the server blocks everything else regardless).
    must_change_password: bool


class SessionUserResponse(UserResponse):
    """The signed-in user plus the CSRF token of the current session (login and /auth/me).

    The frontend keeps the token in memory and sends it as X-CSRF-Token on every POST, PUT,
    PATCH and DELETE except login (A8).
    """

    csrf_token: str


class UserDetailResponse(UserResponse):
    """A user as shown on the admin user list and "my profile": adds status and timestamps.

    Never includes the password hash or any temporary password.
    """

    name: str | None
    is_active: bool
    # Where the user stands in onboarding; decided by user_services.onboarding_status.
    status: OnboardingStatus
    temp_password_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UserListItemResponse(UserDetailResponse):
    """One row of the admin user list: the detail plus the addresses of the mailboxes they own."""

    mailboxes: list[str]


class CreateUserRequest(BaseModel):
    """Body of POST /users (A7, D5): the new user's name, email and role.

    There is deliberately no password field: the server generates a temporary password and
    emails it, so no admin ever chooses or sees a user's password. There is no mailbox field
    either (T-470): a new user starts with no linked mailbox and extra fields are rejected.
    """

    model_config = ConfigDict(extra="forbid")

    name: UserNameField
    email: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=EMAIL_MAX_LENGTH)
    ]
    role: UserRole

    @field_validator("email")
    @classmethod
    def _email_has_at_sign(cls, value: str) -> str:
        """Require an "@"; see LoginRequest for why full validation is not attempted.

        Raises:
            ValueError: If the email contains no "@".
        """
        if "@" not in value:
            raise ValueError("email must contain '@'")
        return value


class ChangePasswordRequest(BaseModel):
    """Body of POST /auth/change-password: the current password and the one to replace it (D8).

    The new password must be 12 to 1024 characters; the "must differ from the current one" rule
    needs the stored password, so core.services.change_password enforces it.
    """

    model_config = ConfigDict(extra="forbid")

    # Not stripped or altered: spaces are part of a password.
    current_password: Annotated[str, Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)]
    new_password: Annotated[
        str, Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    ]


class UpdateUserRequest(BaseModel):
    """Body of PATCH /users/{id} (A7, D10): the user's new name and/or role; at least one."""

    model_config = ConfigDict(extra="forbid")

    name: UserNameField | None = None
    role: UserRole | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> "UpdateUserRequest":
        """Require at least one field so an empty PATCH is a 422, not a silent no-op.

        Raises:
            ValueError: If neither name nor role is given.
        """
        if self.name is None and self.role is None:
            raise ValueError("provide name, role or both")
        return self


class ValidationErrorItem(BaseModel):
    """One rejected field in a 422: where it was, why, and the error type; never the value."""

    model_config = ConfigDict(extra="forbid")

    type: str
    loc: list[str | int]
    msg: str


class ValidationErrorResponse(BaseModel):
    """Body of a 422, exactly as core.errors.validation_error_handler returns it."""

    model_config = ConfigDict(extra="forbid")

    detail: list[ValidationErrorItem]


class ErrorResponse(BaseModel):
    """Body of a 401 or 403: one fixed message, nothing about the user, owner or capability."""

    model_config = ConfigDict(extra="forbid")

    detail: str


class ViewAccessRequest(BaseModel):
    """Body of PUT/DELETE /users/view-access: which rep may read which rep's work (T-220)."""

    model_config = ConfigDict(extra="forbid")

    viewer_id: UUID
    target_id: UUID


class ViewAccessResponse(BaseModel):
    """One read-only view link between two reps."""

    model_config = ConfigDict(from_attributes=True)

    viewer_id: UUID
    target_id: UUID
    created_at: datetime
