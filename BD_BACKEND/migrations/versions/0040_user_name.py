"""add users.name, the optional display name (A7)

Schema change: users gains a nullable name (VARCHAR 255). Needed so the admin user list and the
invite email greeting can show a person's name instead of only their email (A7 decision D3);
the create-user API will require it, while existing users keep it empty and screens fall back
to the email address.

Risks:
- Locking: adding a nullable column without a default is a metadata-only change on PostgreSQL 17.
- Existing users: every row gets NULL; nothing is backfilled and nobody is affected.
- Data loss: downgrade() drops the column, so all stored names are lost.
- Never edit this migration after it is applied.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the nullable name column to users."""
    op.add_column("users", sa.Column("name", sa.String(length=255), nullable=True))


def downgrade() -> None:
    """Drop users.name (stored names are lost)."""
    op.drop_column("users", "name")
