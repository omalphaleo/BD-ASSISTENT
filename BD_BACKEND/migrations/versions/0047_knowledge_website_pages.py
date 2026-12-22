"""add the website source type, knowledge_source_pages and knowledge_chunks.page_id (T-611)

Schema change for Stage 2 of the company knowledge RAG (website import): `knowledge_sources`
gets the value `website` in its source_type CHECK and a nullable `start_url`; a new table
`knowledge_source_pages` records every page of a website source (URL, content hash, the hash
already analysed by the AI, last fetch time, HTTP status, state ok/skipped/failed/vanished and a
short fixed reason) so a re-crawl can tell new, changed, unchanged and vanished pages apart;
`knowledge_chunks` gets a nullable `page_id` pointing at its page. Mirrors app.content.models;
tests/test_user_model.py fails if they drift.

Risks:
- Locking: the source_type CHECK is dropped and re-created on `knowledge_sources` (a small table;
  the new CHECK allows every value the old one did, so existing rows always satisfy it). The two
  ADD COLUMN statements are nullable without a default, so they do not rewrite the table.
- No data inserted or changed.
- Reversibility: downgrade() restores the two-value CHECK, drops both columns and the pages table.
  It first deletes the website sources (their chunks and candidates cascade) because the old CHECK
  would reject them, so every website source, page record and proof-point candidate made from a
  website is lost. Knowledge items already approved from them stay, only unlinked. Never
  downgrade on a database holding real website review decisions.
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_SOURCE_TYPES = ("document", "text")
NEW_SOURCE_TYPES = ("document", "text", "website")
PAGE_STATES = ("ok", "skipped", "failed", "vanished")


def _in_list(column: str, values: Sequence[str]) -> str:
    """SQL for `column IN ('a', 'b', ...)` from fixed values written in this file."""
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def upgrade() -> None:
    """Allow website sources, add the pages table and link chunks to pages."""
    # Widen the source_type CHECK (a CHECK cannot be altered in place, so drop and re-create).
    op.drop_constraint("ck_knowledge_sources_type_valid", "knowledge_sources", type_="check")
    op.create_check_constraint(
        "ck_knowledge_sources_type_valid",
        "knowledge_sources",
        _in_list("source_type", NEW_SOURCE_TYPES),
    )
    # The start URL a website crawl begins at; NULL for documents and pasted text.
    op.add_column("knowledge_sources", sa.Column("start_url", sa.Text(), nullable=True))

    # One row per (source, page URL): what the last crawl did with it.
    op.create_table(
        "knowledge_source_pages",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("analysed_hash", sa.String(length=64), nullable=True),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("state", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        # Pages are deleted with their source.
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["knowledge_sources.id"],
            name="fk_knowledge_source_pages_source_id",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            _in_list("state", PAGE_STATES), name="ck_knowledge_source_pages_state_valid"
        ),
        sa.UniqueConstraint("source_id", "url", name="uq_knowledge_source_pages_source_url"),
    )

    # Which page a chunk came from. SET NULL keeps the chunk (and the candidates and approved
    # items made from it) if a page row is ever removed.
    op.add_column("knowledge_chunks", sa.Column("page_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_knowledge_chunks_page_id",
        "knowledge_chunks",
        "knowledge_source_pages",
        ["page_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_knowledge_chunks_page_id", "knowledge_chunks", ["page_id"])


def downgrade() -> None:
    """Remove the website additions (see the data-loss note in the header)."""
    op.drop_index("ix_knowledge_chunks_page_id", table_name="knowledge_chunks")
    op.drop_constraint("fk_knowledge_chunks_page_id", "knowledge_chunks", type_="foreignkey")
    op.drop_column("knowledge_chunks", "page_id")
    op.drop_table("knowledge_source_pages")
    # The old CHECK would reject website rows, so they go first (chunks and candidates cascade).
    op.execute("DELETE FROM knowledge_sources WHERE source_type = 'website'")
    op.drop_column("knowledge_sources", "start_url")
    op.drop_constraint("ck_knowledge_sources_type_valid", "knowledge_sources", type_="check")
    op.create_check_constraint(
        "ck_knowledge_sources_type_valid",
        "knowledge_sources",
        _in_list("source_type", OLD_SOURCE_TYPES),
    )
