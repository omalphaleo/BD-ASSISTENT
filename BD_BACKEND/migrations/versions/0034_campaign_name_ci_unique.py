"""Enforce case-insensitive, trimmed campaign names.

Revision ID: 0034
Revises: 0033
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep all legacy rows, suffixing duplicates deterministically before adding the constraint.
    op.execute(
        """
        DO $$
        DECLARE item RECORD; candidate TEXT; suffix INTEGER;
        BEGIN
            FOR item IN SELECT id, btrim(name) AS base_name FROM campaigns
                        ORDER BY lower(btrim(name)), created_at, id LOOP
                candidate := item.base_name;
                suffix := 1;
                WHILE EXISTS (
                    SELECT 1 FROM campaigns c
                    WHERE c.id <> item.id AND lower(btrim(c.name)) = lower(candidate)
                ) LOOP
                    suffix := suffix + 1;
                    candidate := left(item.base_name, 255 - length(' (' || suffix || ')'))
                        || ' (' || suffix || ')';
                END LOOP;
                UPDATE campaigns SET name = candidate WHERE id = item.id;
            END LOOP;
        END $$;
        """
    )
    op.create_index(
        "uq_campaigns_name_ci",
        "campaigns",
        [sa.text("lower(btrim(name))")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_campaigns_name_ci", table_name="campaigns")
