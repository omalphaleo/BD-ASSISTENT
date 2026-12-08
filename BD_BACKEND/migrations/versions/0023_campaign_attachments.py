"""add campaign attachments and backfill the admin sign-off

Schema change: new table campaign_attachments (files sent with the first email of a campaign,
metadata only, bytes live in file storage) and outbox_messages.attachments (JSONB list of the
name, size and hash of the files a stored email carried). Data change: every campaign that is
already approved, running, paused or completed gets drafts_approved_at = now, because from this
revision start, resume and send require the admin sign-off (T-211, T-218); without the backfill
those campaigns could never be resumed.

Risks:
- Locking: a new table, one added column with a constant default (metadata-only in PostgreSQL)
  and one UPDATE of the campaigns table, which is small.
- Data: the backfill records "signed off" for campaigns no admin actually reviewed; it is
  stamped with the migration time and has no signing admin (drafts_approved_by_id stays NULL).
- Reversibility: downgrade() drops the table and the column, which loses every attachment
  record (the stored files stay on disk, unreferenced) and the outbox attachment summaries.
  The backfilled sign-offs are NOT removed because they cannot be told from real ones.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023"
down_revision: str | None = "0022b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create campaign_attachments, add the outbox column and backfill sign-offs."""
    op.create_table(
        "campaign_attachments",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.String(120), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(80), nullable=False),
        sa.Column("scan_status", sa.String(11), nullable=False, server_default="not_scanned"),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["campaign_id"],
            ["campaigns.id"],
            ondelete="CASCADE",
            name="fk_campaign_attachments_campaign_id",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_campaign_attachments_created_by_id_users",
        ),
        sa.CheckConstraint(
            "scan_status IN ('not_scanned')", name="ck_campaign_attachments_scan_status_valid"
        ),
        sa.CheckConstraint("size_bytes > 0", name="ck_campaign_attachments_size_positive"),
        sa.UniqueConstraint("storage_key", name="uq_campaign_attachments_storage_key"),
    )
    op.create_index(
        "ix_campaign_attachments_campaign_id", "campaign_attachments", ["campaign_id"]
    )
    op.add_column(
        "outbox_messages",
        sa.Column(
            "attachments",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    # Campaigns past review are treated as signed off, so they can still start, resume and send.
    op.execute(
        "UPDATE campaigns SET drafts_approved_at = now() "
        "WHERE drafts_approved_at IS NULL "
        "AND status IN ('approved', 'running', 'paused', 'completed')"
    )


def downgrade() -> None:
    """Drop the attachment table and the outbox column (attachment records are lost)."""
    op.drop_column("outbox_messages", "attachments")
    op.drop_index("ix_campaign_attachments_campaign_id", table_name="campaign_attachments")
    op.drop_table("campaign_attachments")
