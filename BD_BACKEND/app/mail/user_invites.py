"""Create-and-invite and re-invite of users, plus the admin user list with mailboxes (A7).

Needed because inviting a user touches three modules that `core` may not import: the user
record (core.user_services), the sender mailbox (outreach) and the invite email (mail.invites).
This module sits above all of them (ARCHITECTURE.md dependency direction) and makes the whole
action atomic: the user, the audit rows and the stored invite email are committed together,
and any failure (including a failing sender) rolls all of it back. A new user starts with no
linked mailbox (T-470); mailboxes are assigned on the Mailboxes screen.
The routes in mail.user_invites_api call these functions and add nothing.
The plain temporary password exists only inside these functions: it is generated here, hashed
by core, handed to the InviteSender and dropped; it is never stored, audited or logged.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import User, UserRole
from app.core.passwords import TEMP_PASSWORD_LIFETIME_HOURS, generate_temp_password
from app.core.user_services import (
    UserManagementError,
    create_invited_user,
    list_users,
    reissue_temp_password,
    require_manage_users,
)
from app.mail.connection_contracts import GraphAuthError, GraphError, graph_enabled, is_sendable
from app.mail.invites import InviteEmail, get_invite_sender
from app.outreach.models import Mailbox


class NoSenderMailboxError(UserManagementError):
    """Raised when there is no sender: the admin has no active mailbox and no system sender is set.

    Replaces the earlier "no fallback" rule (D6): since T-470 a configured SYSTEM_SENDER_EMAIL is
    the fallback, so in mock mode this only occurs when that is unset as well. In Graph mode there
    is no fallback (M7-A8): it occurs whenever the admin has no approved mailbox.
    """


class InviteDeliveryError(UserManagementError):
    """Raised when Microsoft Graph could not deliver the invite; nothing was created (M7-A8)."""


class InviteReconnectNeededError(InviteDeliveryError):
    """Raised when the admin's mailbox has no usable Microsoft access: reconnect Outlook (M7-A8)."""


# (status, message) for the errors above, merged into the user-management error table by the API.
INVITE_ERROR_RESPONSES: dict[type[UserManagementError], tuple[int, str]] = {
    NoSenderMailboxError: (
        409,
        "No sender is available: link an active mailbox to your account "
        "or ask an operator to set SYSTEM_SENDER_EMAIL. With Microsoft mail on, "
        "the mailbox must be connected and approved",
    ),
    InviteDeliveryError: (
        502,
        "The invite email could not be delivered, so nothing was created. Try again shortly",
    ),
    InviteReconnectNeededError: (
        409,
        "Your Outlook connection needs to be renewed: reconnect your mailbox, then try again",
    ),
}


def _sender(
    db: Session, admin: User, system_sender_email: str | None
) -> tuple[uuid.UUID | None, str]:
    """The invite's sender as (mailbox id or None, From address).

    The admin's own oldest active mailbox wins (an admin may own several, D-115; the oldest keeps
    the choice stable). Without one, the configured system sender address is used, with no
    mailbox id because it is not a mailbox row. This is what lets user creation work before the
    admin has connected Outlook (T-470).

    With MAIL_PROVIDER=graph (M7-A8) the mailbox must also be approved and there is no
    system-address fallback: that address has no Microsoft token, so Graph could not send as
    it. Refusing here keeps the failure early, before anything is created.

    Raises:
        NoSenderMailboxError: If the admin has no usable mailbox (and, in mock mode, no system
            sender is set).
    """
    mailboxes = db.scalars(
        select(Mailbox)
        .where(Mailbox.owner_id == admin.id, Mailbox.is_active.is_(True))
        .order_by(Mailbox.created_at, Mailbox.id)
    )
    if graph_enabled():
        for candidate in mailboxes:
            if is_sendable(candidate.connection_status):
                return candidate.id, candidate.address
        raise NoSenderMailboxError
    mailbox = mailboxes.first()
    if mailbox is not None:
        return mailbox.id, mailbox.address
    if system_sender_email:
        return None, system_sender_email
    raise NoSenderMailboxError


def _send_invite(
    db: Session,
    admin: User,
    sender: tuple[uuid.UUID | None, str],
    recipient: User,
    login_url: str,
    temporary_password: str,
) -> None:
    """Hand the invite to the active InviteSender (the mock stores it; Graph sends it, M7-A8).

    Raises:
        InviteReconnectNeededError: Microsoft refused the admin mailbox's access (reconnect).
        InviteDeliveryError: Any other Graph failure. Only the error type is kept, so no
            Microsoft detail, address or password can reach the response.
    """
    mailbox_id, from_address = sender
    email = InviteEmail(
        mailbox_id=mailbox_id,
        from_address=from_address,
        to_address=recipient.email,
        recipient_name=recipient.name,
        admin_name=admin.name or admin.email,
        login_url=login_url,
        temporary_password=temporary_password,
        lifetime_hours=TEMP_PASSWORD_LIFETIME_HOURS,
        created_by_id=admin.id,
    )
    try:
        get_invite_sender(db).send(email)
    except GraphAuthError:
        raise InviteReconnectNeededError from None
    except GraphError:
        raise InviteDeliveryError from None


def create_user_with_invite(
    db: Session,
    admin: User,
    *,
    name: str,
    email: str,
    role: UserRole,
    login_url: str,
    system_sender_email: str | None,
    ip_address: str | None,
) -> User:
    """Create a user with a generated temporary password and send the invite.

    The new user starts with no linked mailbox (T-470).

    Args:
        db: Database session; committed by this function on success, rolled back on failure.
        admin: The admin creating the user; the invite is sent from their mailbox, or from the
            system sender address when they have none.
        name: The new user's display name.
        email: The new user's email (normalized by core).
        role: The new user's role.
        login_url: The sign-in URL written into the email.
        system_sender_email: The configured fallback From address, or None.
        ip_address: Client IP for the audit log, or None if unknown.

    Returns:
        The saved user (never carrying the plain password).

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        NoSenderMailboxError: If there is no sender at all (nothing is created).
        InviteDeliveryError: If Graph could not deliver the invite (nothing is created);
            InviteReconnectNeededError when the admin's mailbox must be reconnected.
        EmailAlreadyExistsError: If the email is already registered.
    """
    require_manage_users(admin)
    sender = _sender(db, admin, system_sender_email)
    temporary_password = generate_temp_password()
    try:
        user = create_invited_user(
            db,
            admin,
            name=name,
            email=email,
            role=role,
            temp_password=temporary_password,
            ip_address=ip_address,
        )
        _send_invite(db, admin, sender, user, login_url, temporary_password)
        db.commit()
    except Exception:
        # One transaction: a user without their invite (or an invite for no user) must not exist.
        db.rollback()
        raise
    return user


def resend_user_invite(
    db: Session,
    admin: User,
    user_id: uuid.UUID,
    *,
    login_url: str,
    system_sender_email: str | None,
    ip_address: str | None,
) -> User:
    """Issue a new temporary password to an active user, end their sessions and email them (D11).

    Used as "Resend invite" for a pending user and as "Reset password" for one who already set
    their own. Atomic like create_user_with_invite, with the same sender rule.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        NoSenderMailboxError: If there is no sender (no admin mailbox and no system sender).
        InviteDeliveryError: If Graph could not deliver the invite (see create_user_with_invite).
        UserNotFoundError: If the user does not exist.
        SelfResetError: If the admin targets themselves.
        InactiveTargetError: If the user is deactivated.
    """
    require_manage_users(admin)
    sender = _sender(db, admin, system_sender_email)
    temporary_password = generate_temp_password()
    try:
        user, _ = reissue_temp_password(
            db, admin, user_id, temp_password=temporary_password, ip_address=ip_address
        )
        _send_invite(db, admin, sender, user, login_url, temporary_password)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return user


def mailbox_addresses_of(db: Session, user: User) -> list[str]:
    """The addresses of the active mailboxes one user owns, alphabetically."""
    return list(
        db.scalars(
            select(Mailbox.address)
            .where(Mailbox.owner_id == user.id, Mailbox.is_active.is_(True))
            .order_by(Mailbox.address)
        )
    )


def list_users_with_mailboxes(db: Session, admin: User) -> list[tuple[User, list[str]]]:
    """Every user, ordered by email, with the addresses of the active mailboxes they own.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
    """
    users: Sequence[User] = list_users(db, admin)
    rows = db.execute(
        select(Mailbox.owner_id, Mailbox.address)
        .where(Mailbox.owner_id.in_([u.id for u in users]), Mailbox.is_active.is_(True))
        .order_by(Mailbox.address)
    ).all()
    by_owner: dict[uuid.UUID, list[str]] = {}
    for owner_id, address in rows:
        by_owner.setdefault(owner_id, []).append(address)
    return [(user, by_owner.get(user.id, [])) for user in users]
