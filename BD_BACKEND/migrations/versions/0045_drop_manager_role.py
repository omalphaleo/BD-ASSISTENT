"""remove the manager value from the user_role enum (T-600)

Schema and data change: the product now has two roles, admin and rep (shown as "User" in the
screens). Every existing user with role 'manager' becomes 'rep' (least privilege; an admin can
promote them again on the Users screen), then the `user_role` enum is rebuilt as (rep, admin)
because PostgreSQL cannot drop a single enum value in place. Needed so the database can no longer
hold a role the application does not know.

Risks:
- Locking: the column type change rewrites the users table under an ACCESS EXCLUSIVE lock; the
  table is small (one row per person), so it is brief.
- Data: managers lose their manager-only abilities (assign leads, review duplicates, remove
  opt-outs, see everyone's campaigns); nothing else is deleted.
- Data loss: downgrade() restores the old enum shape but cannot know who used to be a manager,
  so those users stay 'rep'.
- Never edit this migration after it is applied.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Turn managers into reps, then rebuild user_role without 'manager'."""
    # Data first, so the type conversion below cannot fail on a removed value.
    op.execute("UPDATE users SET role = 'rep' WHERE role = 'manager'")
    op.execute("ALTER TYPE user_role RENAME TO user_role_old")
    op.execute("CREATE TYPE user_role AS ENUM ('rep', 'admin')")
    op.execute(
        "ALTER TABLE users ALTER COLUMN role TYPE user_role USING role::text::user_role"
    )
    op.execute("DROP TYPE user_role_old")


def downgrade() -> None:
    """Restore the three-value enum; former managers stay 'rep' (not recoverable)."""
    op.execute("ALTER TYPE user_role RENAME TO user_role_new")
    op.execute("CREATE TYPE user_role AS ENUM ('rep', 'manager', 'admin')")
    op.execute(
        "ALTER TABLE users ALTER COLUMN role TYPE user_role USING role::text::user_role"
    )
    op.execute("DROP TYPE user_role_new")
