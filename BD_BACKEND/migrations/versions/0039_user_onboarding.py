"""user onboarding: forced-reset columns on users and the system_emails table (A7)

Schema change: users gains must_change_password (default false), temp_password_expires_at and
invited_by_id (FK users, SET NULL); a new table system_emails keeps the mock InviteSender's copy
of each staff invite email (kind user_invite). Needed so an admin can create a user with a
temporary password that must be replaced at first login (A7), and so the invite email has a
home until Microsoft Graph delivery arrives in M7.

Risks:
- Locking: ADD COLUMN with a constant default is a metadata-only change on PostgreSQL 17, and
  the new CHECK is validated against existing rows (all false/NULL, so it passes at once).
- Existing users: every row gets must_change_password = false, so nobody is forced to reset.
- Data loss: downgrade() drops the three columns and the whole system_emails table, so recorded
  invite emails and who-invited-whom are lost. No password is ever stored in either place.
- Never edit this migration after it is applied.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the onboarding columns to users and create system_emails."""
    # Forced-reset flag; server_default backfills every existing user with false.
    op.add_column(
        "users",
        sa.Column(
            "must_change_password", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "users", sa.Column("temp_password_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("users", sa.Column("invited_by_id", sa.Uuid(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_users_invited_by_id_users",
        "users",
        "users",
        ["invited_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_users_invited_by_id", "users", ["invited_by_id"])
    op.create_check_constraint(
        "ck_users_temp_expiry_needs_pending_change",
        "users",
        "temp_password_expires_at IS NULL OR must_change_password",
    )

    # The mock InviteSender's stored copy of staff emails (never holds the temporary password).
    op.create_table(
        "system_emails",
        sa.Column(
            "id", sa.Uuid(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column("kind", sa.String(length=11), nullable=False),
        sa.Column("to_address", sa.String(length=320), nullable=False),
        sa.Column("from_address", sa.String(length=320), nullable=False),
        sa.Column("mailbox_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("body_html", sa.Text(), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("internet_message_id", sa.String(length=255), nullable=False),
        sa.Column("created_by_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('user_invite')", name="ck_system_emails_kind"),
        sa.ForeignKeyConstraint(
            ["mailbox_id"],
            ["mailboxes.id"],
            name="fk_system_emails_mailbox_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name="fk_system_emails_created_by_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("internet_message_id", name="uq_system_emails_internet_message_id"),
    )
    op.create_index("ix_system_emails_created_at", "system_emails", ["created_at"])


def downgrade() -> None:
    """Drop system_emails and the onboarding columns (recorded invites, inviter links are lost)."""
    op.drop_index("ix_system_emails_created_at", table_name="system_emails")
    op.drop_table("system_emails")
    op.drop_constraint("ck_users_temp_expiry_needs_pending_change", "users", type_="check")
    op.drop_index("ix_users_invited_by_id", table_name="users")
    op.drop_constraint("fk_users_invited_by_id_users", "users", type_="foreignkey")
    op.drop_column("users", "invited_by_id")
    op.drop_column("users", "temp_password_expires_at")
    op.drop_column("users", "must_change_password")
