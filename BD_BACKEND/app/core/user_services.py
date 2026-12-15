"""User management business logic: list, create (invited), rename, change role, re-invite,
deactivate and reactivate users.

Needed so the admin user screens and "my profile" share one tested implementation with the
safeguards and audit trail the plan requires (plan.md sections 4 and 14-A, module S). The
routes in core.api call these functions and add nothing; every mutating function re-checks
the MANAGE_USERS capability itself so no other caller can skip it.

Design choices:
- Mutating functions commit themselves, like core.services; the audit row and the change
  are written in the same transaction, so they succeed or fail together. The two A7 invite
  functions (create_invited_user, reissue_temp_password) are the exception: they do not
  commit, because mail.user_invites commits them together with the invite email. They live
  here, not in mail, so core never imports a higher module (ARCHITECTURE.md).
- Admin safeguards: an admin cannot deactivate or demote themselves, and the last active
  admin can never be deactivated or demoted (the system would lock everyone out of admin).
- Deactivating a user revokes all their sessions in the same transaction.
- Passwords are hashed with the existing Argon2id helper and never stored or logged in clear.
"""

import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import services as audit
from app.audit.services import AuditAction
from app.core.clock import now
from app.core.models import RepViewAccess, User, UserRole
from app.core.passwords import TEMP_PASSWORD_LIFETIME_HOURS, hash_password
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.core.schemas import OnboardingStatus
from app.core.services import normalize_email, revoke_all_user_sessions

OBJECT_TYPE_USER = "user"


class UserManagementError(Exception):
    """Base class for expected, user-facing failures of user management."""


class UserNotFoundError(UserManagementError):
    """Raised when the target user id does not exist."""


class EmailAlreadyExistsError(UserManagementError):
    """Raised when creating a user whose email (case-insensitive) is already taken."""


class SelfModificationError(UserManagementError):
    """Raised when an admin tries to deactivate or demote their own account."""


class SelfViewAccessError(UserManagementError):
    """Raised when a view link would point a rep at themselves."""


class LastAdminError(UserManagementError):
    """Raised when a change would leave the system without an active admin."""


class SelfResetError(UserManagementError):
    """Raised when an admin tries to re-invite or reset their own account (A7)."""


class InactiveTargetError(UserManagementError):
    """Raised when re-inviting a deactivated user; they must be reactivated first (A7, D11)."""


def require_manage_users(actor: User) -> None:
    """Object-level re-check that the acting user may manage users.

    Raises:
        PermissionDeniedError: If the actor's role does not grant MANAGE_USERS.
    """
    if not has_permission(actor, Permission.MANAGE_USERS):
        raise PermissionDeniedError


def _get_user_for_update(db: Session, user_id: uuid.UUID) -> User:
    """Load a user and lock the row so concurrent changes to it are serialised.

    Raises:
        UserNotFoundError: If no user has this id.
    """
    user = db.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if user is None:
        raise UserNotFoundError
    return user


def _lock_active_admin_count(db: Session) -> int:
    """Count active admins while locking their rows.

    The lock makes two admins who deactivate each other at the same moment queue up, so the
    second one sees the first one's result and the last-admin rule cannot be raced.
    """
    admin_ids = db.execute(
        select(User.id)
        .where(User.role == UserRole.ADMIN, User.is_active.is_(True))
        .with_for_update()
    ).all()
    return len(admin_ids)


def _guard_admin_loss(db: Session, actor: User, target: User) -> None:
    """Apply the safeguards for any change that removes an admin's active admin status.

    Raises:
        SelfModificationError: If the actor is the target.
        LastAdminError: If the target is the only active admin.
    """
    if actor.id == target.id:
        raise SelfModificationError
    # Only an active admin counts towards the minimum; others cannot be "the last admin".
    if target.role == UserRole.ADMIN and target.is_active and _lock_active_admin_count(db) <= 1:
        raise LastAdminError


def list_users(db: Session, actor: User) -> list[User]:
    """Return every user, ordered by email.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
    """
    require_manage_users(actor)
    return list(db.execute(select(User).order_by(User.email)).scalars())


def onboarding_status(user: User) -> OnboardingStatus:
    """Classify a user for the admin user list: inactive, pending, expired or active (A7).

    "pending" is a user who has not yet replaced an admin-issued temporary password, "expired"
    one whose temporary password has lapsed (an admin must re-invite them). The server decides
    this so the frontend holds no onboarding rules. Uses core.clock.now(), like login.
    """
    if not user.is_active:
        return "inactive"
    if not user.must_change_password:
        return "active"
    expires_at = user.temp_password_expires_at
    if expires_at is not None and expires_at <= now():
        return "expired"
    return "pending"


def create_invited_user(
    db: Session,
    actor: User,
    *,
    name: str,
    email: str,
    role: UserRole,
    temp_password: str,
    ip_address: str | None,
) -> User:
    """Add a user holding an admin-issued temporary password that must be replaced (A7, D5).

    Does NOT commit: the caller (mail.user_invites) commits together with the invite email so a
    user is never saved without their invite, and an invite is never recorded for a missing
    user. The audit row is written in the same transaction.

    Args:
        db: Database session; flushed but not committed here.
        actor: The admin creating the user.
        name: The new user's display name (already trimmed by the API schema).
        email: The new user's email; normalized (trimmed, lower-cased) here.
        temp_password: The temporary password; hashed with Argon2id, never stored, audited or
            logged in clear.
        role: The new user's role.
        ip_address: Client IP for the audit log, or None if unknown.

    Returns:
        The new (flushed) user, with must_change_password set and a 48-hour expiry.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        EmailAlreadyExistsError: If the email is already registered (any letter case).
    """
    require_manage_users(actor)
    normalized = normalize_email(email)
    # Fast check for a friendly error; the unique index still guards the concurrent case below.
    taken = db.execute(
        select(func.count()).select_from(User).where(func.lower(User.email) == normalized)
    ).scalar_one()
    if taken:
        raise EmailAlreadyExistsError

    user = User(
        name=name,
        email=normalized,
        password_hash=hash_password(temp_password),
        role=role,
        must_change_password=True,
        temp_password_expires_at=now() + timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS),
        invited_by_id=actor.id,
    )
    try:
        # A savepoint, so a lost race on the unique email undoes only this insert and leaves
        # the caller's transaction usable.
        with db.begin_nested():
            db.add(user)
            db.flush()
    except IntegrityError:
        raise EmailAlreadyExistsError from None
    audit.record(
        db,
        action=AuditAction.USER_CREATED,
        actor_user_id=actor.id,
        object_type=OBJECT_TYPE_USER,
        object_id=str(user.id),
        summary={"email": normalized, "role": role.value, "invited": True},
        ip_address=ip_address,
    )
    return user


def reissue_temp_password(
    db: Session,
    actor: User,
    user_id: uuid.UUID,
    *,
    temp_password: str,
    ip_address: str | None,
) -> tuple[User, bool]:
    """Give an existing active user a fresh temporary password and end their sessions (D11).

    Serves both "Resend invite" (the user never signed in) and "Reset password" (they forgot
    it): either way the old password stops working, a new 48-hour one is set, the forced reset
    is switched on again and every session is revoked in the same transaction. Does NOT commit;
    the caller commits together with the invite email.

    Args:
        db: Database session; flushed but not committed here.
        actor: The admin issuing the new password.
        user_id: The user receiving it.
        temp_password: The new temporary password; hashed, never stored or audited in clear.
        ip_address: Client IP for the audit log, or None if unknown.

    Returns:
        The user, and whether they had still been pending their first password change.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        UserNotFoundError: If the user does not exist.
        SelfResetError: If the admin targets their own account (they would lock themselves out).
        InactiveTargetError: If the user is deactivated (reactivate them first).
    """
    require_manage_users(actor)
    target = _get_user_for_update(db, user_id)
    if actor.id == target.id:
        raise SelfResetError
    if not target.is_active:
        raise InactiveTargetError
    was_pending = target.must_change_password
    target.password_hash = hash_password(temp_password)
    target.must_change_password = True
    target.temp_password_expires_at = now() + timedelta(hours=TEMP_PASSWORD_LIFETIME_HOURS)
    target.invited_by_id = actor.id
    audit.record(
        db,
        action=AuditAction.USER_INVITE_RESENT,
        actor_user_id=actor.id,
        object_type=OBJECT_TYPE_USER,
        object_id=str(target.id),
        summary={"was_pending": was_pending},
        ip_address=ip_address,
    )
    # Same transaction: the old password and every session signed in with it end together.
    revoke_all_user_sessions(db, target.id, commit=False)
    return target, was_pending


def update_user(
    db: Session,
    actor: User,
    user_id: uuid.UUID,
    *,
    name: str | None,
    role: UserRole | None,
    ip_address: str | None,
) -> User:
    """Change a user's name and/or role; each change is audited and a no-op writes nothing.

    The role goes first because it can be refused by the admin safeguards (change_role); only
    then is the name written, so a refused role change leaves the user untouched.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        UserNotFoundError: If the user does not exist.
        SelfModificationError: If an admin tries to change their own role.
        LastAdminError: If a role change would demote the only active admin.
    """
    require_manage_users(actor)
    if role is not None:
        change_role(db, actor, user_id, role=role, ip_address=ip_address)
    # change_role commits and releases its row lock, so the user is (re)loaded and locked here.
    target = _get_user_for_update(db, user_id)
    if name is not None and name != target.name:
        previous = target.name
        target.name = name
        audit.record(
            db,
            action=AuditAction.USER_UPDATED,
            actor_user_id=actor.id,
            object_type=OBJECT_TYPE_USER,
            object_id=str(target.id),
            summary={"fields": ["name"], "had_name": previous is not None},
            ip_address=ip_address,
        )
        db.commit()
    else:
        db.rollback()  # nothing to write: release the lock taken above
    return target


def change_role(
    db: Session, actor: User, user_id: uuid.UUID, *, role: UserRole, ip_address: str | None
) -> User:
    """Change a user's role and audit the before and after roles.

    Setting the role a user already has is a no-op: nothing is written or audited.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        UserNotFoundError: If the user does not exist.
        SelfModificationError: If an admin tries to change their own role.
        LastAdminError: If this would demote the only active admin.
    """
    require_manage_users(actor)
    target = _get_user_for_update(db, user_id)
    if target.role == role:
        return target
    # Any role change away from admin is "losing an admin"; promotions need no safeguard,
    # but changing your own role is refused in every direction to keep the rule simple.
    if target.role == UserRole.ADMIN:
        _guard_admin_loss(db, actor, target)
    elif actor.id == target.id:
        raise SelfModificationError
    previous_role = target.role
    target.role = role
    audit.record(
        db,
        action=AuditAction.USER_ROLE_CHANGED,
        actor_user_id=actor.id,
        object_type=OBJECT_TYPE_USER,
        object_id=str(target.id),
        summary={"from": previous_role.value, "to": role.value},
        ip_address=ip_address,
    )
    db.commit()
    return target


def deactivate_user(
    db: Session, actor: User, user_id: uuid.UUID, *, ip_address: str | None
) -> User:
    """Deactivate a user, revoke all their sessions and audit it. Idempotent.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        UserNotFoundError: If the user does not exist.
        SelfModificationError: If an admin tries to deactivate themselves.
        LastAdminError: If the user is the only active admin.
    """
    require_manage_users(actor)
    target = _get_user_for_update(db, user_id)
    if not target.is_active:
        return target
    _guard_admin_loss(db, actor, target)
    target.is_active = False
    audit.record(
        db,
        action=AuditAction.USER_DISABLED,
        actor_user_id=actor.id,
        object_type=OBJECT_TYPE_USER,
        object_id=str(target.id),
        ip_address=ip_address,
    )
    # Commits the deactivation and the audit row together with the revocations, so a
    # deactivated user can never still hold a working session.
    revoke_all_user_sessions(db, target.id)
    return target


def reactivate_user(
    db: Session, actor: User, user_id: uuid.UUID, *, ip_address: str | None
) -> User:
    """Reactivate a deactivated user and audit it. Idempotent. Old sessions stay revoked.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        UserNotFoundError: If the user does not exist.
    """
    require_manage_users(actor)
    target = _get_user_for_update(db, user_id)
    if target.is_active:
        return target
    target.is_active = True
    audit.record(
        db,
        action=AuditAction.USER_ENABLED,
        actor_user_id=actor.id,
        object_type=OBJECT_TYPE_USER,
        object_id=str(target.id),
        ip_address=ip_address,
    )
    db.commit()
    return target


def _require_rep_pair(db: Session, viewer_id: uuid.UUID, target_id: uuid.UUID) -> None:
    """Both users must exist, be different people and both be reps (view links are rep-to-rep).

    Raises:
        SelfViewAccessError: If viewer and target are the same user.
        UserNotFoundError: If either user does not exist or is not a rep.
    """
    if viewer_id == target_id:
        raise SelfViewAccessError
    for user_id in (viewer_id, target_id):
        user = db.get(User, user_id)
        if user is None or user.role is not UserRole.REP:
            raise UserNotFoundError


def list_view_access(db: Session, actor: User) -> list[RepViewAccess]:
    """Every view link, newest first (admin only).

    Raises:
        PermissionDeniedError: If the actor may not manage users.
    """
    require_manage_users(actor)
    return list(db.scalars(select(RepViewAccess).order_by(RepViewAccess.created_at.desc())))


def grant_view_access(
    db: Session, actor: User, *, viewer_id: uuid.UUID, target_id: uuid.UUID, ip_address: str | None
) -> RepViewAccess:
    """Let rep `viewer_id` read rep `target_id`'s campaigns, drafts and outbox. Idempotent, audited.

    Read-only by design: every edit, approval and send stays owner-only (T-220).

    Raises:
        PermissionDeniedError: If the actor may not manage users.
        SelfViewAccessError: If viewer and target are the same user.
        UserNotFoundError: If either user is missing or not a rep.
    """
    require_manage_users(actor)
    _require_rep_pair(db, viewer_id, target_id)
    link = db.get(RepViewAccess, (viewer_id, target_id))
    if link is None:
        link = RepViewAccess(viewer_id=viewer_id, target_id=target_id)
        db.add(link)
        audit.record(
            db,
            action=AuditAction.USER_VIEW_ACCESS_GRANTED,
            actor_user_id=actor.id,
            object_type=OBJECT_TYPE_USER,
            object_id=str(viewer_id),
            summary={"target_id": str(target_id)},
            ip_address=ip_address,
        )
    db.commit()
    return link


def revoke_view_access(
    db: Session, actor: User, *, viewer_id: uuid.UUID, target_id: uuid.UUID, ip_address: str | None
) -> None:
    """Remove a view link. Idempotent, audited when a link existed.

    Raises:
        PermissionDeniedError: If the actor may not manage users.
    """
    require_manage_users(actor)
    link = db.get(RepViewAccess, (viewer_id, target_id))
    if link is not None:
        db.delete(link)
        audit.record(
            db,
            action=AuditAction.USER_VIEW_ACCESS_REVOKED,
            actor_user_id=actor.id,
            object_type=OBJECT_TYPE_USER,
            object_id=str(viewer_id),
            summary={"target_id": str(target_id)},
            ip_address=ip_address,
        )
    db.commit()
