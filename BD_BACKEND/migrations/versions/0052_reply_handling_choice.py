"""reply_classifications: how a reply was handled, and the "other" result (T-675)

Schema change on reply_classifications: three nullable columns, ai_category (the app's result
before a person changed or confirmed it), handled_via ('ai' or 'manual') and handled_note (the
rep's note or "Other" text, 200 characters), their CHECK constraints, and "other" added to the
allowed categories. Needed for "Handle by AI / Handle manually" when marking a reply handled.

Risks:
- Locking: adding nullable columns without a default does not rewrite the table. Recreating and
  adding CHECKs takes a brief ACCESS EXCLUSIVE lock and scans the table once.
- Existing data: nothing is rewritten or backfilled; replies handled earlier keep empty values.
- Data loss: downgrade() drops the three columns, so original results, the handling choice and
  notes are lost, and turns "other" into "unclear" because the old CHECK refuses it. None of
  this can be restored.
- Never edit this migration after it is applied.

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "reply_classifications"
CATEGORY_CHECK = "ck_reply_classifications_category_valid"
OLD_CATEGORIES = (
    "interested",
    "not_now",
    "not_interested",
    "out_of_office",
    "wrong_person",
    "unsubscribe",
    "unclear",
    "unclassified",
)
NEW_CATEGORIES = (*OLD_CATEGORIES, "other")
# Width of the existing category column (set by "not_interested"); "other" fits it unchanged.
CATEGORY_LENGTH = max(len(value) for value in NEW_CATEGORIES)
NEW_CHECKS = (
    "ck_reply_classifications_ai_category_valid",
    "ck_reply_classifications_handled_via_valid",
    "ck_reply_classifications_handled_via_has_time",
)


def _in_list(column: str, values: Sequence[str]) -> str:
    """SQL text of `column IN (...)` for constant values."""
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _replace_category_check(values: Sequence[str]) -> None:
    """Drop and recreate the CHECK that limits category to the given values."""
    op.drop_constraint(CATEGORY_CHECK, TABLE, type_="check")
    op.create_check_constraint(CATEGORY_CHECK, TABLE, _in_list("category", values))


def upgrade() -> None:
    """Add the columns and checks and allow "other"; existing rows are untouched."""
    # The original result, kept when a person changes `category`.
    op.add_column(TABLE, sa.Column("ai_category", sa.String(CATEGORY_LENGTH), nullable=True))
    # Accepted the AI result, or chose one. Empty for replies handled before this migration.
    op.add_column(TABLE, sa.Column("handled_via", sa.String(6), nullable=True))
    # Optional note, or the text of "Other".
    op.add_column(TABLE, sa.Column("handled_note", sa.String(200), nullable=True))
    _replace_category_check(NEW_CATEGORIES)
    op.create_check_constraint(NEW_CHECKS[0], TABLE, _in_list("ai_category", NEW_CATEGORIES))
    op.create_check_constraint(NEW_CHECKS[1], TABLE, _in_list("handled_via", ("ai", "manual")))
    # A choice is only recorded together with the handling time.
    op.create_check_constraint(
        NEW_CHECKS[2], TABLE, "handled_via IS NULL OR handled_at IS NOT NULL"
    )


def downgrade() -> None:
    """Turn "other" into "unclear", then drop the checks and columns (their data is lost)."""
    op.execute("UPDATE reply_classifications SET category = 'unclear' WHERE category = 'other'")
    for name in NEW_CHECKS:
        op.drop_constraint(name, TABLE, type_="check")
    _replace_category_check(OLD_CATEGORIES)
    for column in ("handled_note", "handled_via", "ai_category"):
        op.drop_column(TABLE, column)
