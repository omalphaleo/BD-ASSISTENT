"""Schema tests for the A7 onboarding columns, users.name and system_emails (migrations 0039, 0040).

Needed because the forced-reset flag, its expiry CHECK, the inviter link and the staff-email
record are enforced by the database; these tests prove the defaults and constraints hold on a
real migrated PostgreSQL, so the A7 services built later can rely on them.
"""

from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.models import User, UserRole
from app.mail.models import SystemEmail, SystemEmailKind


def _staff_email(**overrides: object) -> SystemEmail:
    """Build an unsaved synthetic invite email; tests override only the field under test."""
    values: dict[str, object] = {
        "kind": SystemEmailKind.USER_INVITE,
        "to_address": "newhire@example.com",
        "from_address": "admin@example.com",
        "subject": "Your Alphaleo BD account",
        "body_html": "<p>Welcome</p>",
        "body_text": "Welcome",
        "internet_message_id": "<invite-1@example.com>",
    }
    values.update(overrides)
    return SystemEmail(**values)


def test_new_user_defaults_to_no_forced_reset(db_session: Session, user: User) -> None:
    """A user created the old way is not forced to reset and has no expiry or inviter."""
    db_session.refresh(user)

    assert user.must_change_password is False
    assert user.temp_password_expires_at is None
    assert user.invited_by_id is None


def test_user_name_is_optional_and_can_be_stored(db_session: Session, user: User) -> None:
    """A user without a name is valid (name is NULL); a name given on creation is kept (0040)."""
    db_session.refresh(user)
    assert user.name is None

    named = User(
        email="named@example.com",
        password_hash="not-a-real-hash",
        role=UserRole.REP,
        name="Priya Shah",
    )
    db_session.add(named)
    db_session.flush()
    db_session.refresh(named)

    assert named.name == "Priya Shah"


def test_invited_user_stores_flag_expiry_and_inviter(db_session: Session, user: User) -> None:
    """A pending invite keeps the flag, a UTC expiry and the inviting admin's id."""
    invited = User(
        email="new@example.com",
        password_hash="not-a-real-hash",
        role=UserRole.REP,
        must_change_password=True,
        temp_password_expires_at=now() + timedelta(hours=48),
        invited_by_id=user.id,
    )
    db_session.add(invited)
    db_session.flush()
    db_session.refresh(invited)

    assert invited.must_change_password is True
    assert invited.temp_password_expires_at is not None
    assert invited.temp_password_expires_at.tzinfo is not None
    assert invited.invited_by_id == user.id


def test_expiry_without_pending_change_is_rejected(
    assert_rejected: Callable[[object, str], None],
) -> None:
    """An expiry on a user who is not pending a reset violates the CHECK constraint."""
    bad = User(
        email="bad@example.com",
        password_hash="not-a-real-hash",
        role=UserRole.REP,
        must_change_password=False,
        temp_password_expires_at=now() + timedelta(hours=48),
    )

    assert_rejected(bad, "ck_users_temp_expiry_needs_pending_change")


def test_deleting_the_inviter_keeps_the_invited_user(db_session: Session, user: User) -> None:
    """Deleting the inviting admin sets invited_by_id to NULL (SET NULL) and keeps the user."""
    invited = User(
        email="kept@example.com",
        password_hash="not-a-real-hash",
        role=UserRole.REP,
        invited_by_id=user.id,
    )
    db_session.add(invited)
    db_session.flush()

    db_session.delete(user)
    db_session.flush()
    db_session.refresh(invited)

    assert invited.invited_by_id is None


def test_system_email_is_stored_with_generated_fields(db_session: Session, user: User) -> None:
    """A valid invite record gets an id and a timezone-aware created_at and keeps its kind."""
    email = _staff_email(created_by_id=user.id)
    db_session.add(email)
    db_session.flush()

    stored = db_session.scalars(select(SystemEmail)).one()
    assert stored.id is not None
    assert stored.kind == SystemEmailKind.USER_INVITE
    assert stored.created_at.tzinfo is not None
    assert stored.mailbox_id is None  # no mailbox link is required (system fallback mailbox)


def test_system_email_unknown_kind_is_rejected(
    assert_rejected: Callable[[object, str], None],
) -> None:
    """A kind outside the allowed list violates ck_system_emails_kind."""
    bad = _staff_email()
    bad.kind = "newsletter"  # type: ignore[assignment]  # bypasses the enum on purpose

    assert_rejected(bad, "ck_system_emails_kind")


def test_system_email_duplicate_message_id_is_rejected(
    db_session: Session, assert_rejected: Callable[[object, str], None]
) -> None:
    """Two records with the same Message-ID violate the unique constraint."""
    db_session.add(_staff_email())
    db_session.flush()

    assert_rejected(_staff_email(to_address="other@example.com"), "uq_system_emails_internet")
