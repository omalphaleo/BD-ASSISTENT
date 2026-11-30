"""widen companies.naics and companies.sic from 16 to 255 characters

Schema change: the two industry-code columns on companies grow from String(16) to String(255).
Needed because Apollo exports put several codes in one cell (for example "81392, 531120, 523940",
21 characters), which overflowed String(16); PostgreSQL refused the value and the whole row was
rejected as "unexpected_error". Widening keeps every code and lets those rows import.
Mirrors app.leads.models.Company; the model tests fail if the two drift.

Risks:
- Locking: raising a VARCHAR limit is metadata-only in PostgreSQL 9.2+, so no table rewrite.
- Data: no rows are changed.
- Reversibility: downgrade() narrows the columns back to 16 and FAILS if any stored value is
  longer than 16 characters; clean or truncate those values first. Nothing is lost silently.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_LENGTH = 255
_OLD_LENGTH = 16


def upgrade() -> None:
    """Widen both code columns so a multi-code Apollo cell fits."""
    for column in ("naics", "sic"):
        op.alter_column(
            "companies",
            column,
            existing_type=sa.String(length=_OLD_LENGTH),
            type_=sa.String(length=_NEW_LENGTH),
            existing_nullable=True,
        )


def downgrade() -> None:
    """Narrow the columns back to 16; fails if a stored value is longer (see Risks)."""
    for column in ("sic", "naics"):
        op.alter_column(
            "companies",
            column,
            existing_type=sa.String(length=_NEW_LENGTH),
            type_=sa.String(length=_OLD_LENGTH),
            existing_nullable=True,
        )
