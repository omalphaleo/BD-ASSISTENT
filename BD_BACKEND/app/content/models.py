"""SQLAlchemy models for the content module: voice, profiles, knowledge base, structures, versions.

Needed so M4 can store the writing guidance the AI drafts from: the global voice and the size
and industry profiles (D-085), the knowledge base with its pgvector embeddings (D-088), the
hybrid email structures (D-084, D-112) and the version snapshots that let admins restore
defaults (D-112). Migration 0009 creates the same schema. Tables only in M1 task B6: no
service reads or writes them yet and nothing is seeded. Fixed-value columns are VARCHAR plus a
named CHECK (not native enums), like the other modules. T-607 adds the company knowledge
sources, chunks and proof-point candidates (migration 0046). T-611 adds website sources: the
`website` source type and `start_url`, the `knowledge_source_pages` table and `page_id` on chunks
(migration 0047).
"""

import enum
import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text  # aliased: several models have a column named `text`
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.config import EMBEDDING_DIMENSION
from app.core.clock import now
from app.core.model_helpers import TimestampMixin, enum_column, in_check, uuid_pk
from app.db import Base

# EMBEDDING_DIMENSION (size of every stored vector) lives in app.config so the Docker build check
# can use it without importing this module; it is re-exported here for the models and tests.


class SizeProfileKey(enum.StrEnum):
    """The three company-size bands (D-085)."""

    SMB = "smb"  # 1-200 employees
    MID_MARKET = "mid_market"  # 201-1,000
    ENTERPRISE = "enterprise"  # above 1,000


class IndustryProfileKey(enum.StrEnum):
    """The industries with their own guidance, plus the General fallback (D-037, D-085)."""

    MANUFACTURING = "manufacturing"
    REAL_ESTATE = "real_estate"
    RETAIL = "retail"
    HOSPITALITY = "hospitality"
    HEALTHCARE = "healthcare"
    IT_SERVICES = "it_services"
    GENERAL = "general"


class KnowledgeItemType(enum.StrEnum):
    """Kind of knowledge item; case studies arrive once leadership approves them (D-088)."""

    SOLUTION = "solution"
    CASE_STUDY = "case_study"


class KnowledgeItemStatus(enum.StrEnum):
    """Lifecycle of a knowledge item; only approved items reach the AI (D-088)."""

    DRAFT = "draft"
    APPROVED = "approved"
    RETIRED = "retired"


class KnowledgeSourceType(enum.StrEnum):
    """Where a knowledge source's text came from: an uploaded file, pasted text or a website.

    `website` was added in T-611 (migration 0047); the source then stores its start URL and its
    pages are listed in `knowledge_source_pages`.
    """

    DOCUMENT = "document"
    TEXT = "text"
    WEBSITE = "website"


class KnowledgePageState(enum.StrEnum):
    """What the last crawl did with one page of a website source (T-611).

    ok: fetched and read. skipped: deliberately not read (robots.txt, junk path, not HTML, too
    large, duplicate content, refused redirect). failed: could not be fetched (timeout, error).
    vanished: it was read before and a later crawl found it gone; nothing derived from it is
    retired automatically.
    """

    OK = "ok"
    SKIPPED = "skipped"
    FAILED = "failed"
    VANISHED = "vanished"


class KnowledgeSourceStatus(enum.StrEnum):
    """Pipeline stage of a source: uploaded, extracting text, chunked (AI steps), ready, failed."""

    UPLOADED = "uploaded"
    EXTRACTING = "extracting"
    CHUNKED = "chunked"
    READY = "ready"
    FAILED = "failed"


class CandidateVerdict(enum.StrEnum):
    """Result of the automatic filters: pending (survived, shown to the admin) or auto_rejected."""

    PENDING = "pending"
    AUTO_REJECTED = "auto_rejected"


class CandidateReviewState(enum.StrEnum):
    """The admin's decision. `retired` means its source was retired before a decision was made."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    RETIRED = "retired"


class AutoRejectReason(enum.StrEnum):
    """Why a candidate was hidden by the automatic filters (admin can still rescue it)."""

    TOO_VAGUE = "too_vague"
    NOT_USEFUL = "not_useful"
    NOT_IN_SOURCE = "not_in_source"
    DUPLICATE = "duplicate"
    NOT_JUDGED = "not_judged"


class EmailStructureStep(enum.StrEnum):
    """Which email of the three-step sequence a structure describes (D-084)."""

    FIRST_EMAIL = "first_email"
    FOLLOW_UP_1 = "follow_up_1"
    FOLLOW_UP_2 = "follow_up_2"


class SectionKind(enum.StrEnum):
    """Whether the app inserts a section or the AI writes it (D-084, D-112)."""

    FIXED = "fixed"
    AI = "ai"


class ConfigType(enum.StrEnum):
    """What a ConfigVersion snapshot belongs to (D-112)."""

    VOICE = "voice"
    SIZE_PROFILE = "size_profile"
    INDUSTRY_PROFILE = "industry_profile"
    EMAIL_STRUCTURE = "email_structure"
    # The company signature details (migration 0044); their values live in the settings table.
    COMPANY_PROFILE = "company_profile"


class ProfileGuidanceMixin:
    """The guidance fields shared by size and industry profiles (Q-CONTENT-08, D-085).

    Free text, empty until an admin fills it in; the default texts are seeded by M4.
    """

    pain_points: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    # The offering(s) to lead with, from the four Alphaleo offerings (D-035).
    offerings: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    tone: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    avoid: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    example_phrases: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=sql_text("''")
    )


# --- Voice and profiles ---


class VoiceSetting(TimestampMixin, Base):
    """The one global voice: company description, differentiator, tone, banned words (D-085)."""

    __tablename__ = "voice_settings"

    id: Mapped[uuid.UUID] = uuid_pk()
    # Always true; the unique index on it allows only one row (same trick as the compliance
    # gate), so "the voice" is never ambiguous.
    singleton: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sql_text("true")
    )
    company_description: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=sql_text("''")
    )
    differentiator: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    tone: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    # Words the AI must never use; validators check drafts against this list.
    banned_words: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=sql_text("'{}'")
    )
    # SET NULL keeps the voice when the admin who last edited it is deleted.
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_voice_settings_updated_by_users"),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint("singleton", name="ck_voice_settings_singleton_true"),
        Index("uq_voice_settings_singleton", "singleton", unique=True),
        Index("ix_voice_settings_updated_by", "updated_by"),
    )


class SizeProfile(ProfileGuidanceMixin, TimestampMixin, Base):
    """Guidance for one company-size band, picked by the lead's employee count (D-085)."""

    __tablename__ = "size_profiles"

    id: Mapped[uuid.UUID] = uuid_pk()
    key: Mapped[SizeProfileKey] = mapped_column(enum_column(SizeProfileKey), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # Inclusive employee range this profile applies to; no max means "and above".
    min_employees: Mapped[int] = mapped_column(Integer, nullable=False)
    max_employees: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        in_check("key", SizeProfileKey, "ck_size_profiles_key_valid"),
        CheckConstraint("min_employees >= 0", name="ck_size_profiles_min_employees_not_negative"),
        CheckConstraint(
            "max_employees IS NULL OR max_employees >= min_employees",
            name="ck_size_profiles_employee_range_ordered",
        ),
        UniqueConstraint("key", name="uq_size_profiles_key"),
    )


class IndustryProfile(ProfileGuidanceMixin, TimestampMixin, Base):
    """Guidance for one industry, or the General fallback (D-085)."""

    __tablename__ = "industry_profiles"

    id: Mapped[uuid.UUID] = uuid_pk()
    key: Mapped[IndustryProfileKey] = mapped_column(enum_column(IndustryProfileKey), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)

    __table_args__ = (
        in_check("key", IndustryProfileKey, "ck_industry_profiles_key_valid"),
        UniqueConstraint("key", name="uq_industry_profiles_key"),
    )


# --- Knowledge base ---


class KnowledgeItem(TimestampMixin, Base):
    """One knowledge-base entry (a solution description now, case studies later; D-088).

    Only approved items are given to the AI. Editing the body changes content_hash, which is
    how a stale embedding is detected (plan section 10).
    """

    __tablename__ = "knowledge_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    type: Mapped[KnowledgeItemType] = mapped_column(enum_column(KnowledgeItemType), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[KnowledgeItemStatus] = mapped_column(
        enum_column(KnowledgeItemStatus),
        nullable=False,
        default=KnowledgeItemStatus.DRAFT,
        server_default=sql_text("'draft'"),
    )
    # SHA-256 hex of the body, computed by the knowledge service when the body is saved.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Which company sizes / industries the item is relevant to; retrieval filters on these.
    size_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=sql_text("'{}'")
    )
    industry_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=sql_text("'{}'")
    )
    # SET NULL keeps the item when the user who wrote or approved it is deleted.
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_knowledge_items_created_by_users"),
        nullable=True,
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_knowledge_items_approved_by_users"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set by the embedding job when it gives up (M4-A1, migration 0017); NULL means no failure.
    # Only the exception class name is kept, never item text or a provider message.
    embedding_failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    embedding_error_class: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __table_args__ = (
        in_check("type", KnowledgeItemType, "ck_knowledge_items_type_valid"),
        in_check("status", KnowledgeItemStatus, "ck_knowledge_items_status_valid"),
        # The status must agree with its timestamps: approved needs approved_at, retired needs
        # retired_at (and keeps approved_at as history), draft and approved are never retired.
        CheckConstraint(
            "(status = 'draft' AND retired_at IS NULL)"
            " OR (status = 'approved' AND approved_at IS NOT NULL AND retired_at IS NULL)"
            " OR (status = 'retired' AND retired_at IS NOT NULL)",
            name="ck_knowledge_items_status_matches_timestamps",
        ),
        Index("ix_knowledge_items_status", "status"),
        Index("ix_knowledge_items_size_tags", "size_tags", postgresql_using="gin"),
        Index("ix_knowledge_items_industry_tags", "industry_tags", postgresql_using="gin"),
        Index("ix_knowledge_items_created_by", "created_by"),
        Index("ix_knowledge_items_approved_by", "approved_by"),
    )


class KnowledgeEmbedding(TimestampMixin, Base):
    """The vector for one knowledge item, with the model and hash it was made from.

    At most one per item. Retrieval uses only items whose embedding exists and whose
    content_hash equals the item's current hash. No vector index: exact search is enough at
    MVP volumes and one can be added later (plan section 10).
    """

    __tablename__ = "knowledge_embeddings"

    id: Mapped[uuid.UUID] = uuid_pk()
    knowledge_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "knowledge_items.id", ondelete="CASCADE", name="fk_knowledge_embeddings_item_id"
        ),
        nullable=False,
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSION), nullable=False)
    # Embedding model that produced the vector; a configured-model change flags old rows.
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    # Hash of the item body at embedding time; compared with knowledge_items.content_hash.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        CheckConstraint(
            f"dimension = {EMBEDDING_DIMENSION}", name="ck_knowledge_embeddings_dimension_matches"
        ),
        UniqueConstraint("knowledge_item_id", name="uq_knowledge_embeddings_knowledge_item_id"),
    )


# --- Company knowledge sources (T-607): documents and pasted text -> chunks -> candidates ---


class KnowledgeSource(TimestampMixin, Base):
    """One document or pasted text an admin gave us as raw material for proof points.

    The pipeline job moves `status` forward and sets `chunk_count`. Candidate counts are not
    stored: they are counted from `knowledge_candidates`, so they can never drift. The partial
    unique index makes "same content, not retired" a duplicate the database itself refuses.
    """

    __tablename__ = "knowledge_sources"

    id: Mapped[uuid.UUID] = uuid_pk()
    source_type: Mapped[KnowledgeSourceType] = mapped_column(
        enum_column(KnowledgeSourceType), nullable=False
    )
    # File name or "pasted text" label; display only, never part of a storage path.
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # SHA-256 hex of the file bytes (document), of the pasted text (text) or of the normalised
    # start URL (website), so "same start URL, not retired" is a duplicate too.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Server-generated key under UPLOAD_DIR/knowledge; NULL for pasted text (see text_body).
    storage_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Pasted text is small, so it lives here instead of in a file; NULL for documents.
    text_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[KnowledgeSourceStatus] = mapped_column(
        enum_column(KnowledgeSourceStatus),
        nullable=False,
        default=KnowledgeSourceStatus.UPLOADED,
        server_default=sql_text("'uploaded'"),
    )
    # Website sources only (T-611): the normalised start URL the crawl begins at.
    start_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Readable reason for a failure. Never holds document text.
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Readable note when a cap cut the work short (too many chunks or AI calls).
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    chunk_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_knowledge_sources_created_by_users"),
        nullable=True,
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        in_check("source_type", KnowledgeSourceType, "ck_knowledge_sources_type_valid"),
        in_check("status", KnowledgeSourceStatus, "ck_knowledge_sources_status_valid"),
        CheckConstraint("size_bytes >= 0", name="ck_knowledge_sources_size_not_negative"),
        CheckConstraint("chunk_count >= 0", name="ck_knowledge_sources_chunks_not_negative"),
        Index(
            "uq_knowledge_sources_active_content_hash",
            "content_hash",
            unique=True,
            postgresql_where=sql_text("retired_at IS NULL"),
        ),
        Index("ix_knowledge_sources_created_by", "created_by"),
    )


class KnowledgeSourcePage(TimestampMixin, Base):
    """One page of a website source and what the last crawl did with it (T-611).

    Needed so a re-crawl can tell new, changed, unchanged and vanished pages apart. The page text
    itself is not stored here: only its hash, the status and a short fixed reason. `content_hash`
    is the hash of the page's extracted text at the last fetch; `analysed_hash` is the hash that
    went through the AI steps. They differ exactly while a page still has to be analysed, which is
    also what makes the job safe to retry after a crash.
    """

    __tablename__ = "knowledge_source_pages"

    id: Mapped[uuid.UUID] = uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "knowledge_sources.id", ondelete="CASCADE", name="fk_knowledge_source_pages_source_id"
        ),
        nullable=False,
    )
    # The normalised page URL (no fragment, no tracking parameters).
    url: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    analysed_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[KnowledgePageState] = mapped_column(
        enum_column(KnowledgePageState), nullable=False
    )
    # Short fixed wording ("blocked by robots.txt"); never page text.
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (
        in_check("state", KnowledgePageState, "ck_knowledge_source_pages_state_valid"),
        UniqueConstraint("source_id", "url", name="uq_knowledge_source_pages_source_url"),
    )


class KnowledgeChunk(Base):
    """One piece of a source's text. Raw material only: never embedded, never sent to the composer.

    The stored text is already redacted (emails, phones and LinkedIn URLs replaced by a marker);
    `had_contact_details` records that this happened. `proof_worthy` is the rule-based
    pre-filter's verdict: only those chunks are sent to the AI.
    """

    __tablename__ = "knowledge_chunks"

    id: Mapped[uuid.UUID] = uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "knowledge_sources.id", ondelete="CASCADE", name="fk_knowledge_chunks_source_id"
        ),
        nullable=False,
    )
    # Website sources only (T-611): the page this chunk came from. NULL for documents and text, and
    # for chunks of an older version of a page that changed (kept, with their candidates).
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "knowledge_source_pages.id", ondelete="SET NULL", name="fk_knowledge_chunks_page_id"
        ),
        nullable=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # Where it came from: the nearest heading and/or "page N". Display only.
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    had_contact_details: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    proof_worthy: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )

    __table_args__ = (
        UniqueConstraint("source_id", "chunk_index", name="uq_knowledge_chunks_source_index"),
        Index("ix_knowledge_chunks_page_id", "page_id"),
    )


class KnowledgeCandidate(TimestampMixin, Base):
    """One proof point the AI proposed from a chunk, with its filter result and review state.

    `content_hash` is the hash of the normalised text as the AI wrote it and never changes, even
    when the admin edits `text`; it is the rejection memory: a rejected hash is never shown again,
    and an approved one stays approved. Approval creates a knowledge item (type case_study).
    """

    __tablename__ = "knowledge_candidates"

    id: Mapped[uuid.UUID] = uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "knowledge_sources.id", ondelete="CASCADE", name="fk_knowledge_candidates_source_id"
        ),
        nullable=False,
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "knowledge_chunks.id", ondelete="CASCADE", name="fk_knowledge_candidates_chunk_id"
        ),
        nullable=False,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    verdict: Mapped[CandidateVerdict] = mapped_column(
        enum_column(CandidateVerdict),
        nullable=False,
        default=CandidateVerdict.PENDING,
        server_default=sql_text("'pending'"),
    )
    auto_reason: Mapped[AutoRejectReason | None] = mapped_column(
        enum_column(AutoRejectReason), nullable=True
    )
    review_state: Mapped[CandidateReviewState] = mapped_column(
        enum_column(CandidateReviewState),
        nullable=False,
        default=CandidateReviewState.PENDING,
        server_default=sql_text("'pending'"),
    )
    knowledge_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "knowledge_items.id", ondelete="SET NULL", name="fk_knowledge_candidates_item_id"
        ),
        nullable=True,
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="SET NULL", name="fk_knowledge_candidates_reviewed_by_users"
        ),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        in_check("verdict", CandidateVerdict, "ck_knowledge_candidates_verdict_valid"),
        in_check("auto_reason", AutoRejectReason, "ck_knowledge_candidates_reason_valid"),
        in_check("review_state", CandidateReviewState, "ck_knowledge_candidates_review_valid"),
        # A reason exists exactly when the filters rejected the candidate.
        CheckConstraint(
            "(verdict = 'auto_rejected' AND auto_reason IS NOT NULL)"
            " OR (verdict = 'pending' AND auto_reason IS NULL)",
            name="ck_knowledge_candidates_reason_matches_verdict",
        ),
        Index("ix_knowledge_candidates_source_review", "source_id", "review_state"),
        Index("ix_knowledge_candidates_chunk_id", "chunk_id"),
        Index("ix_knowledge_candidates_content_hash", "content_hash"),
        Index("ix_knowledge_candidates_item_id", "knowledge_item_id"),
    )


class IndustryProfileItem(Base):
    """Link saying an industry profile may draw on a knowledge item (Q-CONTENT-08)."""

    __tablename__ = "industry_profile_items"

    industry_profile_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "industry_profiles.id", ondelete="CASCADE", name="fk_industry_profile_items_profile_id"
        ),
        primary_key=True,
    )
    knowledge_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "knowledge_items.id", ondelete="CASCADE", name="fk_industry_profile_items_item_id"
        ),
        primary_key=True,
    )

    __table_args__ = (Index("ix_industry_profile_items_knowledge_item_id", "knowledge_item_id"),)


# --- Email structures ---


class EmailStructure(TimestampMixin, Base):
    """The layout of one email in the sequence, with its word limits (D-084)."""

    __tablename__ = "email_structures"

    id: Mapped[uuid.UUID] = uuid_pk()
    step: Mapped[EmailStructureStep] = mapped_column(
        enum_column(EmailStructureStep), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # First email 80-120 words, follow-ups 70 and 50 at most (Q-CONTENT-07); no minimum for those.
    min_words: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_words: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        in_check("step", EmailStructureStep, "ck_email_structures_step_valid"),
        CheckConstraint("max_words > 0", name="ck_email_structures_max_words_positive"),
        CheckConstraint(
            "min_words IS NULL OR (min_words > 0 AND min_words <= max_words)",
            name="ck_email_structures_min_words_in_range",
        ),
        UniqueConstraint("step", name="uq_email_structures_step"),
    )


class StructureSection(TimestampMixin, Base):
    """One section of an email structure: fixed text the app inserts, or an AI instruction."""

    __tablename__ = "structure_sections"

    id: Mapped[uuid.UUID] = uuid_pk()
    structure_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "email_structures.id", ondelete="CASCADE", name="fk_structure_sections_structure_id"
        ),
        nullable=False,
    )
    # 1-based order inside the email.
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[SectionKind] = mapped_column(enum_column(SectionKind), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # The exact text for a fixed section; the writing instruction for an AI section.
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    max_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Optional sections (the proof point) are left out when nothing approved fits.
    is_optional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )

    __table_args__ = (
        in_check("kind", SectionKind, "ck_structure_sections_kind_valid"),
        CheckConstraint("position >= 1", name="ck_structure_sections_position_positive"),
        CheckConstraint(
            "max_chars IS NULL OR max_chars > 0", name="ck_structure_sections_max_chars_positive"
        ),
        # DEFERRABLE so an admin reordering sections can swap positions inside one transaction.
        UniqueConstraint(
            "structure_id",
            "position",
            name="uq_structure_sections_structure_id_position",
            deferrable=True,
            initially="DEFERRED",
        ),
    )


# --- Versions ---


class ConfigVersion(Base):
    """An immutable snapshot of a voice, profile, structure or the company details.

    Taken on every admin edit; lets admins view history and restore the defaults (D-112).
    config_id has no foreign key because it points at one of several different tables, chosen
    by config_type (for the company details it is a fixed id, since their values are rows of
    the settings table).
    """

    __tablename__ = "config_versions"

    id: Mapped[uuid.UUID] = uuid_pk()
    config_type: Mapped[ConfigType] = mapped_column(enum_column(ConfigType), nullable=False)
    config_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    # 1 for the first snapshot of this configuration, then +1 per edit (set by the service).
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[object] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_config_versions_created_by_users"),
        nullable=True,
    )
    # Time comes only from core.clock.now(), so no server-side default.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )

    __table_args__ = (
        in_check("config_type", ConfigType, "ck_config_versions_config_type_valid"),
        CheckConstraint("version_number >= 1", name="ck_config_versions_version_number_positive"),
        UniqueConstraint(
            "config_type",
            "config_id",
            "version_number",
            name="uq_config_versions_config_type_config_id_version_number",
        ),
        Index("ix_config_versions_created_by", "created_by"),
    )
