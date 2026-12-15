"""mailbox connections: approval status, encrypted tokens, OAuth state, Graph draft ids (M7-A0)

Schema change for Milestone 7 (Microsoft Graph, T-470, T-471):
- mailboxes gains the Mailbox Approval Gate state (connection_status, connected_at, approved_by_id,
  approved_at, status_note, microsoft_account_id).
- mailbox_tokens (new) holds one encrypted Microsoft refresh token per mailbox, with a key_version
  so the encryption key can be rotated.
- oauth_states (new) holds the single-use OAuth `state` hash and the encrypted PKCE verifier.
- outreach_messages gains graph_draft_id and graph_message_id for the draft-then-send crash window.
- notifications.type is widened from 21 to 24 characters and its CHECK accepts the three new
  mailbox alert types.
Needed so the connect flow, approval gate, Graph sender and recovery (M7-A1 onwards) have their
tables and so the gate can be read by `outreach` without importing `mail`.

Risks:
- Locking: adding nullable columns, or columns with a constant default, is metadata-only on
  PostgreSQL 17. Recreating the notifications CHECK and widening its VARCHAR scans a small table
  once; the ALTER takes a brief ACCESS EXCLUSIVE lock.
- Existing rows: every mailbox gets connection_status 'not_connected', which changes nothing while
  MAIL_PROVIDER=mock (the gate is only applied for graph). No mailbox is approved by this
  migration. Existing queue rows and notifications are untouched.
- Data loss: downgrade() drops mailbox_tokens and oauth_states, so every stored token and pending
  sign-in is lost (users must reconnect), and it deletes the new notification types before
  narrowing the column. The dropped mailbox columns lose their status, approver and account id.
- Never edit this migration after it is applied.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONNECTION_STATUSES = ("not_connected", "pending_approval", "approved", "rejected", "revoked")
OLD_NOTIFICATION_TYPES = (
    "failed_send",
    "new_reply",
    "draft_needs_attention",
    "sla_reminder",
    "approval_requested",
    "override_requested",
    "override_decided",
    "changes_submitted",
    "changes_decided",
)
NEW_NOTIFICATION_TYPES = (
    *OLD_NOTIFICATION_TYPES,
    "mailbox_pending_approval",
    "mailbox_decided",
    "mailbox_needs_reconnect",
)
OLD_TYPE_LENGTH = 21  # len("draft_needs_attention")
NEW_TYPE_LENGTH = 24  # len("mailbox_pending_approval")


def _in_list(column: str, values: Sequence[str]) -> str:
    """The CHECK expression limiting a column to the given values."""
    return f"{column} IN (" + ", ".join(repr(v) for v in values) + ")"


def upgrade() -> None:
    """Add the gate columns, both token tables, the queue draft ids and the notification types."""
    # --- mailboxes: Mailbox Approval Gate state -------------------------------------------
    # server_default backfills every existing row with 'not_connected' (no behaviour change).
    op.add_column(
        "mailboxes",
        sa.Column(
            "connection_status",
            sa.String(length=16),
            server_default="not_connected",
            nullable=False,
        ),
    )
    op.add_column("mailboxes", sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("mailboxes", sa.Column("approved_by_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("mailboxes", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("mailboxes", sa.Column("status_note", sa.String(length=500), nullable=True))
    op.add_column(
        "mailboxes", sa.Column("microsoft_account_id", sa.String(length=64), nullable=True)
    )
    op.create_foreign_key(
        "fk_mailboxes_approved_by_id_users",
        "mailboxes",
        "users",
        ["approved_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_mailboxes_connection_status_valid",
        "mailboxes",
        _in_list("connection_status", CONNECTION_STATUSES),
    )
    # One Microsoft account maps to one mailbox row (NULLs are allowed many times).
    op.create_unique_constraint(
        "uq_mailboxes_microsoft_account_id", "mailboxes", ["microsoft_account_id"]
    )

    # --- mailbox_tokens: the encrypted refresh token, one per mailbox ----------------------
    op.create_table(
        "mailbox_tokens",
        sa.Column(
            "id", sa.Uuid(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column("mailbox_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("encrypted_refresh_token", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("scope", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("key_version >= 1", name="ck_mailbox_tokens_key_version_positive"),
        sa.ForeignKeyConstraint(
            ["mailbox_id"],
            ["mailboxes.id"],
            name="fk_mailbox_tokens_mailbox_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("mailbox_id", name="uq_mailbox_tokens_mailbox_id"),
    )

    # --- oauth_states: single-use state and encrypted PKCE verifier -------------------------
    op.create_table(
        "oauth_states",
        sa.Column(
            "id", sa.Uuid(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column("state_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("encrypted_code_verifier", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("expires_at > created_at", name="ck_oauth_states_expires_after_created"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_oauth_states_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name="fk_oauth_states_session_id_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("state_hash", name="uq_oauth_states_state_hash"),
    )
    op.create_index("ix_oauth_states_user_id", "oauth_states", ["user_id"])
    op.create_index("ix_oauth_states_expires_at", "oauth_states", ["expires_at"])

    # --- outreach_messages: Graph draft ids for the crash window (spike note 03) ------------
    op.add_column(
        "outreach_messages", sa.Column("graph_draft_id", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "outreach_messages", sa.Column("graph_message_id", sa.String(length=255), nullable=True)
    )

    # --- notifications.type: three new mailbox alert types ----------------------------------
    # The column is a VARCHAR sized to the longest old value, so it is widened before the CHECK
    # is recreated with the longer "mailbox_pending_approval".
    op.alter_column(
        "notifications",
        "type",
        existing_type=sa.String(length=OLD_TYPE_LENGTH),
        type_=sa.String(length=NEW_TYPE_LENGTH),
        existing_nullable=False,
    )
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_type_valid", "notifications", _in_list("type", NEW_NOTIFICATION_TYPES)
    )


def downgrade() -> None:
    """Undo everything above (tokens, pending sign-ins, gate state and draft ids are lost)."""
    # Remove rows that would violate the old CHECK and fit the old column before narrowing it.
    op.execute(
        "DELETE FROM notifications WHERE type IN "
        "('mailbox_pending_approval', 'mailbox_decided', 'mailbox_needs_reconnect')"
    )
    op.drop_constraint("ck_notifications_type_valid", "notifications", type_="check")
    op.create_check_constraint(
        "ck_notifications_type_valid", "notifications", _in_list("type", OLD_NOTIFICATION_TYPES)
    )
    op.alter_column(
        "notifications",
        "type",
        existing_type=sa.String(length=NEW_TYPE_LENGTH),
        type_=sa.String(length=OLD_TYPE_LENGTH),
        existing_nullable=False,
    )

    op.drop_column("outreach_messages", "graph_message_id")
    op.drop_column("outreach_messages", "graph_draft_id")

    op.drop_index("ix_oauth_states_expires_at", table_name="oauth_states")
    op.drop_index("ix_oauth_states_user_id", table_name="oauth_states")
    op.drop_table("oauth_states")
    op.drop_table("mailbox_tokens")

    op.drop_constraint("uq_mailboxes_microsoft_account_id", "mailboxes", type_="unique")
    op.drop_constraint("ck_mailboxes_connection_status_valid", "mailboxes", type_="check")
    op.drop_constraint("fk_mailboxes_approved_by_id_users", "mailboxes", type_="foreignkey")
    op.drop_column("mailboxes", "microsoft_account_id")
    op.drop_column("mailboxes", "status_note")
    op.drop_column("mailboxes", "approved_at")
    op.drop_column("mailboxes", "approved_by_id")
    op.drop_column("mailboxes", "connected_at")
    op.drop_column("mailboxes", "connection_status")
