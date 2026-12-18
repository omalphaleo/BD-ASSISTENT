"""approval_email_deliveries: idempotency record for rep-to-admin approval emails

Schema change: new table approval_email_deliveries (request_key, admin_id, mailbox_id, sent_at)
with a unique (request_key, admin_id). Needed so the `notifications.send_approval_email` job,
which emails every admin from the rep's mailbox when a rep submits an approval request, can be
retried by the worker without emailing the same admin twice.

Risks:
- Locking: creating a new table takes no lock on existing tables.
- Existing data: none is touched or backfilled.
- Data loss: downgrade() drops the table, so the record of which admins were already emailed is
  lost; a request still being retried at that moment could then be emailed again.
- Never edit this migration after it is applied.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table, its unique key (the idempotency guard) and the admin index.

    This migration was first numbered 0042, which clashed with `0042_config_type_company_profile`
    from another branch. A database that already ran it under the old number has the table, so
    it is skipped there (such a database is re-stamped to 0041 and upgraded again).
    """
    if "approval_email_deliveries" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "approval_email_deliveries",
        sa.Column(
            "id", sa.Uuid(as_uuid=True), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column("request_key", sa.String(length=255), nullable=False),
        sa.Column("admin_id", sa.Uuid(), nullable=False),
        sa.Column("mailbox_id", sa.Uuid(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["admin_id"],
            ["users.id"],
            name="fk_approval_email_deliveries_admin_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["mailbox_id"],
            ["mailboxes.id"],
            name="fk_approval_email_deliveries_mailbox_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "request_key", "admin_id", name="uq_approval_email_deliveries_request_admin"
        ),
    )
    op.create_index(
        "ix_approval_email_deliveries_admin_id", "approval_email_deliveries", ["admin_id"]
    )


def downgrade() -> None:
    """Drop the table (the record of already-emailed admins is lost)."""
    op.drop_index("ix_approval_email_deliveries_admin_id", table_name="approval_email_deliveries")
    op.drop_table("approval_email_deliveries")
