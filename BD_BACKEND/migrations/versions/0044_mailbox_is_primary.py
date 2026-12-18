"""mailboxes.is_primary: the owner's chosen main mailbox (T-578)

Schema change: mailboxes gains is_primary (boolean, NOT NULL, default false) and a partial
unique index uq_mailboxes_owner_primary on (owner_id) WHERE is_primary, so one owner can have at
most one primary mailbox. Needed so an admin or rep with several connected Outlook accounts can
choose which one sends staff mail such as the approval-request email.

Risks:
- Locking: adding a column with a constant default is metadata-only on PostgreSQL 17; the
  partial index is built over a small table with every row false, so it is empty and instant.
- Existing data: every mailbox starts non-primary. Nothing is backfilled; until an owner picks
  one, the sender falls back to the first usable mailbox, as before.
- Data loss: downgrade() drops the column and index, so every primary choice is lost.
- Never edit this migration after it is applied.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the flag and the one-primary-per-owner partial unique index.

    First numbered 0043 before a clash with another branch's 0042 was resolved; a database that
    already ran it under that number has the column, so it is skipped there.
    """
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("mailboxes")}
    if "is_primary" in columns:
        return
    op.add_column(
        "mailboxes",
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_index(
        "uq_mailboxes_owner_primary",
        "mailboxes",
        ["owner_id"],
        unique=True,
        postgresql_where=sa.text("is_primary"),
    )


def downgrade() -> None:
    """Drop the index and the column (primary choices are lost)."""
    op.drop_index("uq_mailboxes_owner_primary", table_name="mailboxes")
    op.drop_column("mailboxes", "is_primary")
