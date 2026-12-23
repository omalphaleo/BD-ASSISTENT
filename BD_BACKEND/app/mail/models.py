"""SQLAlchemy models for the mail module: threads, mock outbox, inbound replies, cursors, bounces.

Needed so M5 can store the mock Outbox copy of every sent email, A7 can store the mock copy of
each staff invite email (SystemEmail, migration 0039), M6 can keep matched replies,
their classification and bounces (D-016, D-030, D-094, D-096) and M7 can keep one Microsoft
Graph delta cursor per mailbox, the encrypted refresh token of each connected mailbox
(MailboxToken) and the pending OAuth sign-ins (OAuthState, migration 0041). Migration 0012
creates the original schema. Tables only in M1 task
B9: no sender, poller or classifier exists yet and nothing is seeded. Fixed-value columns are
VARCHAR plus a named CHECK (not native enums), like the other modules.
"""

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.clock import now
from app.core.model_helpers import TimestampMixin, enum_column, in_check, uuid_pk
from app.db import Base

# Longest note (or "Other" text) a rep may add when marking a reply handled.
HANDLED_NOTE_MAX_LENGTH: Final = 200


class ReplyCategory(enum.StrEnum):
    """What a reply is. The six agreed categories (D-030) plus the two safe fallbacks (D-094)."""

    INTERESTED = "interested"
    NOT_NOW = "not_now"
    NOT_INTERESTED = "not_interested"
    OUT_OF_OFFICE = "out_of_office"  # recorded; the sequence continues (D-093)
    WRONG_PERSON = "wrong_person"
    UNSUBSCRIBE = "unsubscribe"
    UNCLEAR = "unclear"  # confidence below the threshold: the rep labels it (D-094)
    UNCLASSIFIED = "unclassified"  # the AI was unavailable: handled like unclear (D-094)
    OTHER = "other"  # set only by a person when marking handled; runs no action (T-675)


class HandledVia(enum.StrEnum):
    """Whether the rep accepted the AI's result or chose one when marking a reply handled."""

    AI = "ai"
    MANUAL = "manual"


class ClassificationMethod(enum.StrEnum):
    """How a category was decided: fixed keyword rules run before the AI, a rep can relabel."""

    RULE = "rule"
    AI = "ai"
    MANUAL = "manual"


class BounceKind(enum.StrEnum):
    """Permanent bounces invalidate the address at once; temporary ones retry once (D-096)."""

    PERMANENT = "permanent"
    TEMPORARY = "temporary"


class MailThread(TimestampMixin, Base):
    """One conversation with a lead: the outgoing messages and the replies that match it."""

    __tablename__ = "mail_threads"

    id: Mapped[uuid.UUID] = uuid_pk()
    # CASCADE on person and campaign: erase-person (D-099) removes the conversation.
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE", name="fk_mail_threads_person_id_people"),
        nullable=False,
    )
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE", name="fk_mail_threads_campaign_id"),
        nullable=False,
    )
    # RESTRICT: a mailbox with threads is deactivated, never deleted.
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="RESTRICT", name="fk_mail_threads_mailbox_id"),
        nullable=False,
    )
    # Microsoft's conversation id; empty until Graph reports it (and always empty in mock mode).
    conversation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The Message-ID values of the thread, used with In-Reply-To / References to match replies.
    internet_message_ids: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # Value of the custom header put on every sent email; the last-resort way to match a reply
    # (reply matching rule 13). Unique so a header value points at exactly one thread.
    match_token: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("match_token", name="uq_mail_threads_match_token"),
        # Graph conversation ids are unique per mailbox; NULLs (not yet known) never clash.
        UniqueConstraint(
            "mailbox_id", "conversation_id", name="uq_mail_threads_mailbox_id_conversation_id"
        ),
        Index("ix_mail_threads_person_id", "person_id"),
        Index("ix_mail_threads_campaign_id", "campaign_id"),
    )


class OutboxMessage(Base):
    """The mock sender's stored copy of an email: exactly what would have been sent."""

    __tablename__ = "outbox_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    # One copy per queue row; the Outbox viewer lists these.
    outreach_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "outreach_messages.id",
            ondelete="CASCADE",
            name="fk_outbox_messages_outreach_message_id",
        ),
        nullable=False,
    )
    to_address: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    body_html: Mapped[str] = mapped_column(Text, nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    # Headers the real send would carry, including the custom match header and unsubscribe mailto.
    headers: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # Name, size and SHA-256 of each file sent with the email (migration 0023, T-218); never the
    # bytes. Empty for follow-ups and for campaigns without attachments.
    attachments: Mapped[object] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # The generated Message-ID, so a simulated reply can point at it with In-Reply-To.
    internet_message_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # Time comes only from core.clock.now(), so no server-side default.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )

    __table_args__ = (
        UniqueConstraint("outreach_message_id", name="uq_outbox_messages_outreach_message_id"),
        UniqueConstraint("internet_message_id", name="uq_outbox_messages_internet_message_id"),
    )


class SystemEmailKind(enum.StrEnum):
    """What a staff-facing system email is for. Only the A7 user invite exists so far."""

    USER_INVITE = "user_invite"


class SystemEmail(Base):
    """The InviteSender's stored copy of an email to a staff member (A7, migration 0039).

    Separate from OutboxMessage on purpose: an outbox row belongs to a prospect queue row and
    carries thread headers and an unsubscribe footer, none of which apply to mail between the
    app and its own users. Until Microsoft Graph is connected (M7) the mock InviteSender only
    stores the email here; in M7 the Graph-backed InviteSender sends it and keeps this row as
    the record. The body must never contain the temporary password (security rule 1).
    """

    __tablename__ = "system_emails"

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[SystemEmailKind] = mapped_column(enum_column(SystemEmailKind), nullable=False)
    to_address: Mapped[str] = mapped_column(String(320), nullable=False)
    # The From address as sent, kept as text so the record survives a mailbox change.
    from_address: Mapped[str] = mapped_column(String(320), nullable=False)
    # The mailbox the email was sent from (the admin's own, or the system notification mailbox).
    # SET NULL keeps this record if the mailbox row is ever removed.
    mailbox_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="SET NULL", name="fk_system_emails_mailbox_id"),
        nullable=True,
    )
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    body_html: Mapped[str] = mapped_column(Text, nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    internet_message_id: Mapped[str] = mapped_column(String(255), nullable=False)
    # The admin who triggered the email; SET NULL keeps the record if that admin is deleted.
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_system_emails_created_by_id_users"),
        nullable=True,
    )
    # Time comes only from core.clock.now(), so no server-side default.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )

    __table_args__ = (
        in_check("kind", SystemEmailKind, "ck_system_emails_kind"),
        UniqueConstraint("internet_message_id", name="uq_system_emails_internet_message_id"),
        Index("ix_system_emails_created_at", "created_at"),
    )


class InboundMessage(Base):
    """A received email that matched a thread. Unmatched mail is dropped, never stored.

    An unsubscribe email outside any thread (D-080) opts the sender out directly; it is then
    stored under the latest email sent to that address, or not at all when none matches.
    """

    __tablename__ = "inbound_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mail_threads.id", ondelete="CASCADE", name="fk_inbound_messages_thread_id"),
        nullable=False,
    )
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="RESTRICT", name="fk_inbound_messages_mailbox_id"),
        nullable=False,
    )
    # The sender's Message-ID: with the mailbox it makes a second poll of the same mail a no-op.
    internet_message_id: Mapped[str] = mapped_column(String(255), nullable=False)
    in_reply_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    from_address: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    # Shown on the reply screen next to the thread; replies are answered in Outlook (D-105).
    body_text: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    # True for a reply made with the mock "Simulate reply" screen.
    is_simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )

    __table_args__ = (
        UniqueConstraint(
            "mailbox_id", "internet_message_id", name="uq_inbound_messages_mailbox_id_message_id"
        ),
        Index("ix_inbound_messages_thread_id", "thread_id"),
        Index("ix_inbound_messages_mailbox_id_received_at", "mailbox_id", "received_at"),
    )


class DeltaCursor(TimestampMixin, Base):
    """The Microsoft Graph delta token of one mailbox, so each poll reads only new mail."""

    __tablename__ = "delta_cursors"

    id: Mapped[uuid.UUID] = uuid_pk()
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="CASCADE", name="fk_delta_cursors_mailbox_id"),
        nullable=False,
    )
    # Empty before the first poll. An expired or reset token triggers a safe full resync.
    delta_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_full_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (UniqueConstraint("mailbox_id", name="uq_delta_cursors_mailbox_id"),)


class ReplyClassification(TimestampMixin, Base):
    """The category of one reply and whether a rep has handled it (D-094, D-105)."""

    __tablename__ = "reply_classifications"

    id: Mapped[uuid.UUID] = uuid_pk()
    inbound_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "inbound_messages.id",
            ondelete="CASCADE",
            name="fk_reply_classifications_inbound_message_id",
        ),
        nullable=False,
    )
    category: Mapped[ReplyCategory] = mapped_column(enum_column(ReplyCategory), nullable=False)
    method: Mapped[ClassificationMethod] = mapped_column(
        enum_column(ClassificationMethod), nullable=False
    )
    # 0 to 1; empty for rule and manual results. Below the admin threshold (default 0.7) a
    # reply becomes "unclear" (D-094).
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # The result before a person first changed or confirmed it; `category` holds the current one.
    ai_category: Mapped[ReplyCategory | None] = mapped_column(
        enum_column(ReplyCategory), nullable=True
    )
    # How the reply was handled and the rep's note (or the "Other" text). Empty for replies
    # handled before these columns existed.
    handled_via: Mapped[HandledVia | None] = mapped_column(enum_column(HandledVia), nullable=True)
    handled_note: Mapped[str | None] = mapped_column(String(HANDLED_NOTE_MAX_LENGTH), nullable=True)
    # The rep marks a reply handled after answering it in Outlook (D-105); SET NULL keeps the
    # record when that rep is deleted.
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    handled_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_reply_classifications_handled_by"),
        nullable=True,
    )

    __table_args__ = (
        in_check("category", ReplyCategory, "ck_reply_classifications_category_valid"),
        in_check("method", ClassificationMethod, "ck_reply_classifications_method_valid"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_reply_classifications_confidence_in_range",
        ),
        # A handler is only recorded together with the handling time.
        CheckConstraint(
            "handled_by IS NULL OR handled_at IS NOT NULL",
            name="ck_reply_classifications_handler_has_time",
        ),
        in_check("ai_category", ReplyCategory, "ck_reply_classifications_ai_category_valid"),
        in_check("handled_via", HandledVia, "ck_reply_classifications_handled_via_valid"),
        CheckConstraint(
            "handled_via IS NULL OR handled_at IS NOT NULL",
            name="ck_reply_classifications_handled_via_has_time",
        ),
        UniqueConstraint("inbound_message_id", name="uq_reply_classifications_inbound_message_id"),
        Index("ix_reply_classifications_handled_by", "handled_by"),
    )


class BounceRecord(Base):
    """A bounce notice matched to the email that bounced (D-096)."""

    __tablename__ = "bounce_records"

    id: Mapped[uuid.UUID] = uuid_pk()
    inbound_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "inbound_messages.id", ondelete="CASCADE", name="fk_bounce_records_inbound_message_id"
        ),
        nullable=False,
    )
    # SET NULL on both: the bounce stays as evidence if the queue row or address is removed.
    outreach_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "outreach_messages.id",
            ondelete="SET NULL",
            name="fk_bounce_records_outreach_message_id",
        ),
        nullable=True,
    )
    person_email_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "person_emails.id", ondelete="SET NULL", name="fk_bounce_records_person_email_id"
        ),
        nullable=True,
    )
    kind: Mapped[BounceKind] = mapped_column(enum_column(BounceKind), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )

    __table_args__ = (
        in_check("kind", BounceKind, "ck_bounce_records_kind_valid"),
        UniqueConstraint("inbound_message_id", name="uq_bounce_records_inbound_message_id"),
        Index("ix_bounce_records_outreach_message_id", "outreach_message_id"),
        Index("ix_bounce_records_person_email_id", "person_email_id"),
    )


class MailboxToken(TimestampMixin, Base):
    """The encrypted Microsoft refresh token of one connected mailbox (M7, T-470).

    Needed so the worker can get short-lived access tokens without the user signing in again.
    The token is stored only encrypted, with a key from the environment (never in the database
    or Git); it is never logged and never returned by the API, and the row is deleted when the
    mailbox is disconnected or revoked. Access tokens are never stored. Written and read only by
    `mail/token_store.py` (M7-A1).
    """

    __tablename__ = "mailbox_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    # CASCADE: removing a mailbox removes its token. One token per mailbox.
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="CASCADE", name="fk_mailbox_tokens_mailbox_id"),
        nullable=False,
    )
    # Fernet ciphertext of the refresh token (bytes, not text, so nothing treats it as readable).
    encrypted_refresh_token: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # Which encryption key wrote the value (1 = MAIL_TOKEN_ENCRYPTION_KEY at the time), so a key
    # rotation can re-encrypt in place without making every user reconnect (T-471 decision 7).
    key_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    # The scopes Microsoft granted, space separated (for example "Mail.Send offline_access").
    scope: Mapped[str] = mapped_column(String(512), nullable=False)

    __table_args__ = (
        CheckConstraint("key_version >= 1", name="ck_mailbox_tokens_key_version_positive"),
        UniqueConstraint("mailbox_id", name="uq_mailbox_tokens_mailbox_id"),
    )


class OAuthState(Base):
    """One pending Microsoft sign-in: the single-use `state` and the PKCE verifier (M7, T-471).

    Needed so the callback can prove the sign-in was started by this user in this session, once.
    Only a hash of the `state` is stored; the PKCE code verifier is stored encrypted. The row is
    marked used when the callback consumes it and expires after a short time; expired rows are
    removed by the connect flow (M7-A2).
    """

    __tablename__ = "oauth_states"

    id: Mapped[uuid.UUID] = uuid_pk()
    # Hex SHA-256 of the state value sent to Microsoft; the raw value is never stored.
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # CASCADE on both: signing out everywhere or removing the user discards pending sign-ins.
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_oauth_states_user_id_users"),
        nullable=False,
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE", name="fk_oauth_states_session_id_sessions"),
        nullable=False,
    )
    # Fernet ciphertext of the PKCE code verifier (it is a secret until the code is exchanged).
    encrypted_code_verifier: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Set when the callback consumes the row; a second use of the same state is refused.
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="ck_oauth_states_expires_after_created"),
        UniqueConstraint("state_hash", name="uq_oauth_states_state_hash"),
        Index("ix_oauth_states_user_id", "user_id"),
        Index("ix_oauth_states_expires_at", "expires_at"),
    )


class OpenClientKind(enum.StrEnum):
    """What fetched the tracked logo: a mail-provider image proxy, an automated bot, or anything
    else (a person's mail client, or a client we cannot tell apart, T-629).
    """

    PROXY = "proxy"  # Gmail/Yahoo image proxies and similar: they load images on delivery
    BOT = "bot"  # link scanners, crawlers and scripts
    OTHER = "other"


class OutreachMessageOpen(Base):
    """One load of the tracked signature logo of a sent email: a "possible open" (T-629).

    Needed so the Outbox and timeline can show whether a lead opened an email. Many rows per
    message are normal (every load is kept). Only the client kind is stored, never the raw
    user agent or the IP address, which would be personal data we do not need. Proxy and bot
    loads are kept but flagged so counts can leave them out, because they are not people.
    """

    __tablename__ = "outreach_message_opens"

    id: Mapped[uuid.UUID] = uuid_pk()
    # CASCADE: erase-person (D-099) removes the queue row, and its open history goes with it.
    outreach_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(
            "outreach_messages.id",
            ondelete="CASCADE",
            name="fk_outreach_message_opens_outreach_message_id",
        ),
        nullable=False,
    )
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now
    )
    client_kind: Mapped[OpenClientKind] = mapped_column(enum_column(OpenClientKind), nullable=False)

    __table_args__ = (
        in_check("client_kind", OpenClientKind, "ck_outreach_message_opens_client_kind_valid"),
        # "Opens of this email, oldest first" (first open, open count).
        Index("ix_outreach_message_opens_message_opened", "outreach_message_id", "opened_at"),
    )
