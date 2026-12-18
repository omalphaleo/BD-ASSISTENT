"""config_versions accepts the new config type "company_profile" (T-523)

Schema change: replaces the CHECK `ck_config_versions_config_type_valid` so that
`config_versions.config_type` also allows 'company_profile'. No table or column is added.
Needed because the company signature details (website, LinkedIn, location, tagline, logo, default
title) are an admin-edited setting with a version history like the voice and the email
structures; their values live in the existing `settings` table and every change saves a
snapshot in `config_versions`. The column is VARCHAR(16) (not a native enum) and the new value
"company_profile" has 15 characters, so only the CHECK changes.

Risks:
- Locking: dropping and re-adding a CHECK scans `config_versions` once (a small table of admin
  edits) under a brief ACCESS EXCLUSIVE lock.
- Existing rows: all current types stay valid, so the re-added constraint cannot fail.
- Data loss: downgrade() first deletes every 'company_profile' version row (the old constraint
  would reject them), so the company details' edit history is lost and cannot be restored. The
  current values in the `settings` table are not touched.
- Renumbered from 0042 to 0044 after merging main, which added 0042 (approval email deliveries)
  and 0043 (mailbox is_primary). upgrade() drops the CHECK with IF EXISTS, so it also runs on a
  database where the constraint already allows 'company_profile' (for example one migrated with
  the earlier numbering): the constraint is simply recreated with the same list.
- Never edit this migration after it is applied.

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONSTRAINT = "ck_config_versions_config_type_valid"
OLD_CONFIG_TYPES = ("voice", "size_profile", "industry_profile", "email_structure")
NEW_CONFIG_TYPES = (*OLD_CONFIG_TYPES, "company_profile")


def _in_list(column: str, values: Sequence[str]) -> str:
    """The CHECK expression limiting a column to the given values."""
    return f"{column} IN (" + ", ".join(repr(v) for v in values) + ")"


def upgrade() -> None:
    """Widen the config_type CHECK to include 'company_profile' (safe to run twice)."""
    # IF EXISTS (and then a fresh add) makes this idempotent: a database whose constraint already
    # lists company_profile gets the same constraint again instead of failing.
    op.execute(sa.text(f"ALTER TABLE config_versions DROP CONSTRAINT IF EXISTS {CONSTRAINT}"))
    op.create_check_constraint(
        CONSTRAINT, "config_versions", _in_list("config_type", NEW_CONFIG_TYPES)
    )


def downgrade() -> None:
    """Narrow the CHECK again, deleting the company profile history first (it would not fit)."""
    op.execute(sa.text("DELETE FROM config_versions WHERE config_type = 'company_profile'"))
    op.drop_constraint(CONSTRAINT, "config_versions", type_="check")
    op.create_check_constraint(
        CONSTRAINT, "config_versions", _in_list("config_type", OLD_CONFIG_TYPES)
    )
