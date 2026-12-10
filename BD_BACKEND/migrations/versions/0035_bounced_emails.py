"""Add bounced_emails: a persistent hard-bounce suppression list.

Revision ID: 0035
Revises: 0034

Needed so a lead that hard-bounced and was then deleted is not re-created (and re-drafted by
AI) when the same import file is uploaded again. New table only; no existing data changes.
Backfill: addresses already flagged invalid on a person are copied in, so bounces recorded
before this migration are covered too. downgrade() drops the table and loses the list; the
is_invalid flags it was seeded from are untouched.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The suppression table: keyed by address, no link to people so erase-person cannot wipe it.
    op.create_table(
        "bounced_emails",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email_normalized", sa.String(320), nullable=False),
        sa.Column("bounced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_campaign_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("bounce_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "email_normalized = lower(btrim(email_normalized))",
            name="ck_bounced_emails_email_normalized_clean",
        ),
    )
    # One row per address; the import check and the upsert both use this index.
    op.create_index(
        "uq_bounced_emails_email_normalized", "bounced_emails", ["email_normalized"], unique=True
    )
    # Backfill from already-invalid addresses (earliest flag time wins per address).
    op.execute(
        """
        INSERT INTO bounced_emails (id, email_normalized, bounced_at, created_at, bounce_reason)
        SELECT gen_random_uuid(), lower(btrim(normalized_address)), min(updated_at), now(),
               'backfilled from invalid address'
        FROM person_emails
        WHERE is_invalid AND btrim(normalized_address) <> ''
        GROUP BY lower(btrim(normalized_address))
        """
    )


def downgrade() -> None:
    op.drop_index("uq_bounced_emails_email_normalized", table_name="bounced_emails")
    op.drop_table("bounced_emails")
