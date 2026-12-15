"""Schema tests for migration 0041: mailbox approval state, token tables, draft ids (M7-A0).

Needed because the Mailbox Approval Gate state, the one-token-per-mailbox rule, the single-use
OAuth state and the widened notification type are enforced by the database; these tests prove the
defaults, constraints and cascades hold on a real migrated PostgreSQL, and that the migration
round-trips on a throwaway database. All data is synthetic.
"""

import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from factories.core import make_user, make_user_session
from factories.notifications import make_notification
from factories.outreach import make_mailbox, make_outreach_message
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.models import MailboxToken, OAuthState
from app.notifications.models import NotificationType
from app.outreach.models import MailboxConnectionStatus

BACKEND_DIR = Path(__file__).resolve().parent.parent
NEW_TYPES = ("mailbox_pending_approval", "mailbox_decided", "mailbox_needs_reconnect")


def alembic_config(url: str) -> Config:
    """An Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture
def migration_0041_url(test_database_url: str) -> Iterator[str]:
    """Create a throwaway "<name>_m0041" database, yield its URL, then drop it."""
    shared_url = make_url(test_database_url)
    name = f"{shared_url.database}_m0041"
    drop_sql = text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin = create_engine(shared_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(drop_sql)
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        yield shared_url.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(drop_sql)
        admin.dispose()


def test_upgrade_creates_the_schema_and_downgrade_removes_it(migration_0041_url: str) -> None:
    """Upgrade to 0041 adds the columns and tables; downgrade to 0040 removes them cleanly.

    Also proves the downgrade deletes new-type notifications first, so narrowing the type column
    and restoring the old CHECK cannot fail on existing rows.
    """
    cfg = alembic_config(migration_0041_url)
    command.upgrade(cfg, "0041")
    engine = create_engine(migration_0041_url)
    try:
        inspector = inspect(engine)
        mailbox_columns = {c["name"]: c for c in inspector.get_columns("mailboxes")}
        for name in (
            "connection_status",
            "connected_at",
            "approved_by_id",
            "approved_at",
            "status_note",
            "microsoft_account_id",
        ):
            assert name in mailbox_columns
        assert {"mailbox_tokens", "oauth_states"} <= set(inspector.get_table_names())
        queue_columns = {c["name"] for c in inspector.get_columns("outreach_messages")}
        assert {"graph_draft_id", "graph_message_id"} <= queue_columns
        type_column = next(c for c in inspector.get_columns("notifications") if c["name"] == "type")
        assert type_column["type"].length == 24

        # A new-type alert exists when the downgrade runs (foreign keys skipped for brevity).
        with engine.begin() as conn:
            conn.execute(text("SET session_replication_role = replica"))
            conn.execute(
                text(
                    "INSERT INTO notifications (id, user_id, type, title, created_at) "
                    "VALUES (:id, :user, 'mailbox_decided', 'Mailbox approved', now())"
                ),
                {"id": uuid.uuid4(), "user": uuid.uuid4()},
            )

        command.downgrade(cfg, "0040")
        inspector = inspect(engine)
        assert not {"mailbox_tokens", "oauth_states"} & set(inspector.get_table_names())
        assert "connection_status" not in {c["name"] for c in inspector.get_columns("mailboxes")}
        queue_after = {c["name"] for c in inspector.get_columns("outreach_messages")}
        assert "graph_draft_id" not in queue_after
        type_column = next(c for c in inspector.get_columns("notifications") if c["name"] == "type")
        assert type_column["type"].length == 21
        with engine.connect() as conn:
            remaining = conn.execute(text("SELECT count(*) FROM notifications")).scalar_one()
        assert remaining == 0
    finally:
        engine.dispose()


def test_new_mailbox_defaults_to_not_connected(db_session: Session) -> None:
    """A mailbox created the old way is not_connected with no approver, account id or note."""
    mailbox = make_mailbox(db_session)
    db_session.refresh(mailbox)

    assert mailbox.connection_status == MailboxConnectionStatus.NOT_CONNECTED
    assert mailbox.connected_at is None
    assert mailbox.approved_by_id is None
    assert mailbox.approved_at is None
    assert mailbox.status_note is None
    assert mailbox.microsoft_account_id is None


def test_connection_status_check_refuses_an_unknown_value(db_session: Session) -> None:
    """A status outside the five allowed values is rejected by the database CHECK."""
    mailbox = make_mailbox(db_session)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text("UPDATE mailboxes SET connection_status = 'maybe' WHERE id = :id"),
                {"id": mailbox.id},
            )


def test_every_connection_status_can_be_stored(db_session: Session) -> None:
    """All five statuses of the gate are accepted by the CHECK."""
    for status in MailboxConnectionStatus:
        mailbox = make_mailbox(db_session, connection_status=status)
        db_session.refresh(mailbox)
        assert mailbox.connection_status == status


def test_microsoft_account_id_is_unique_but_may_repeat_as_null(db_session: Session) -> None:
    """Two mailboxes cannot share a Microsoft account id; any number may have none."""
    make_mailbox(db_session)
    make_mailbox(db_session)  # two NULL ids are fine
    make_mailbox(db_session, microsoft_account_id="acct-1")
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            make_mailbox(db_session, microsoft_account_id="acct-1")


def test_approver_link_is_cleared_when_the_admin_is_deleted(db_session: Session) -> None:
    """Deleting the approving user keeps the mailbox and sets approved_by_id to NULL."""
    admin = make_user(db_session)
    mailbox = make_mailbox(
        db_session,
        connection_status=MailboxConnectionStatus.APPROVED,
        approved_by_id=admin.id,
        approved_at=now(),
    )
    db_session.delete(admin)
    db_session.flush()
    db_session.refresh(mailbox)

    assert mailbox.approved_by_id is None
    assert mailbox.connection_status == MailboxConnectionStatus.APPROVED


def test_mailbox_token_defaults_to_key_version_one(db_session: Session) -> None:
    """A stored token records key version 1 unless told otherwise; the value is kept as bytes."""
    mailbox = make_mailbox(db_session)
    token = MailboxToken(
        mailbox_id=mailbox.id, encrypted_refresh_token=b"ciphertext", scope="Mail.Send"
    )
    db_session.add(token)
    db_session.flush()
    db_session.refresh(token)

    assert token.key_version == 1
    assert token.encrypted_refresh_token == b"ciphertext"


def test_mailbox_has_at_most_one_token(db_session: Session) -> None:
    """A second token row for the same mailbox is refused."""
    mailbox = make_mailbox(db_session)
    db_session.add(MailboxToken(mailbox_id=mailbox.id, encrypted_refresh_token=b"a", scope="s"))
    db_session.flush()
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                MailboxToken(mailbox_id=mailbox.id, encrypted_refresh_token=b"b", scope="s")
            )
            db_session.flush()


def test_token_key_version_must_be_positive(db_session: Session) -> None:
    """Key version 0 is refused by the CHECK."""
    mailbox = make_mailbox(db_session)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                MailboxToken(
                    mailbox_id=mailbox.id,
                    encrypted_refresh_token=b"a",
                    scope="s",
                    key_version=0,
                )
            )
            db_session.flush()


def test_deleting_a_mailbox_deletes_its_token(db_session: Session) -> None:
    """The token row follows its mailbox (ON DELETE CASCADE), so no orphan secret remains."""
    mailbox = make_mailbox(db_session)
    db_session.add(MailboxToken(mailbox_id=mailbox.id, encrypted_refresh_token=b"a", scope="s"))
    db_session.flush()

    db_session.execute(text("DELETE FROM mailboxes WHERE id = :id"), {"id": mailbox.id})

    assert db_session.scalars(select(MailboxToken)).all() == []


def _state(user_id: uuid.UUID, session_id: uuid.UUID, **overrides: object) -> OAuthState:
    """Build an unsaved synthetic OAuth state valid for ten minutes."""
    created = now()
    values: dict[str, object] = {
        "state_hash": "a" * 64,
        "user_id": user_id,
        "session_id": session_id,
        "encrypted_code_verifier": b"ciphertext",
        "created_at": created,
        "expires_at": created + timedelta(minutes=10),
    }
    values.update(overrides)
    return OAuthState(**values)


def test_oauth_state_is_unused_by_default(db_session: Session) -> None:
    """A new pending sign-in has used_at NULL."""
    user = make_user(db_session)
    session = make_user_session(db_session, user=user)
    state = _state(user.id, session.id)
    db_session.add(state)
    db_session.flush()
    db_session.refresh(state)

    assert state.used_at is None


def test_oauth_state_hash_is_unique(db_session: Session) -> None:
    """The same state hash cannot be stored twice."""
    user = make_user(db_session)
    session = make_user_session(db_session, user=user)
    db_session.add(_state(user.id, session.id))
    db_session.flush()
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(_state(user.id, session.id))
            db_session.flush()


def test_oauth_state_must_expire_after_it_is_created(db_session: Session) -> None:
    """An expiry that is not after the creation time is refused."""
    user = make_user(db_session)
    session = make_user_session(db_session, user=user)
    created = now()
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(_state(user.id, session.id, created_at=created, expires_at=created))
            db_session.flush()


def test_deleting_the_session_deletes_its_pending_sign_in(db_session: Session) -> None:
    """Signing out (the session row removed) discards the user's pending OAuth state."""
    user = make_user(db_session)
    session = make_user_session(db_session, user=user)
    db_session.add(_state(user.id, session.id))
    db_session.flush()

    db_session.execute(text("DELETE FROM sessions WHERE id = :id"), {"id": session.id})

    assert db_session.scalars(select(OAuthState)).all() == []


def test_queue_row_graph_ids_default_to_none(db_session: Session) -> None:
    """A mock-path queue row has no Graph draft or message id."""
    message = make_outreach_message(db_session)
    db_session.refresh(message)

    assert message.graph_draft_id is None
    assert message.graph_message_id is None


@pytest.mark.parametrize("notification_type", list(NotificationType))
def test_every_notification_type_is_accepted(
    db_session: Session, notification_type: NotificationType
) -> None:
    """Each type, including the three new mailbox types, passes the widened CHECK and column."""
    notification = make_notification(db_session, type=notification_type)
    db_session.refresh(notification)

    assert notification.type == notification_type


def test_new_notification_types_are_in_the_enum() -> None:
    """The three mailbox alert types exist in NotificationType with the migration's spellings."""
    assert {t.value for t in NotificationType} >= set(NEW_TYPES)


def test_unknown_notification_type_is_refused(db_session: Session) -> None:
    """A type outside the list is still rejected after the CHECK was recreated."""
    user = make_user(db_session)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO notifications (id, user_id, type, title, created_at) "
                    "VALUES (:id, :user, 'mailbox_other', 'x', now())"
                ),
                {"id": uuid.uuid4(), "user": user.id},
            )


def test_models_match_the_migration_check_values(migrated_engine: Engine) -> None:
    """The connection-status CHECK in the database lists exactly the enum's values."""
    with migrated_engine.connect() as conn:
        definition = conn.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_mailboxes_connection_status_valid'"
            )
        ).scalar_one()
    for status in MailboxConnectionStatus:
        assert f"'{status.value}'" in definition
    assert definition.count("'") == 2 * len(MailboxConnectionStatus)
