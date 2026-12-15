"""Reply queries and actions: list, detail, mark handled, relabel and simulate (M6-A7).

Needed so reps can work their replies (D-105) and the admin can try the pipeline without a real
inbox. Business rules live here; replies_api.py is a thin wrapper. Scope (M6-A7 decisions 2, 6, 7):
- Reading: a rep sees replies of campaigns they own or were granted a view of, and of leads they
  own; managers and admins see all, read-only. Another rep's reply is "not found", never
  "forbidden", so its existence is not revealed.
- Acting (mark handled, relabel): only the campaign owner or the lead owner. Everyone else,
  including a view-granted rep, gets "not found".
- The list holds classified replies only; a reply still waiting for triage and a bounce notice
  (which has no category, M6-A5 decision 5) never appear.
Every thread text is plain text (no email HTML). Functions flush and audit but never commit: the
route owns the transaction, like the outreach routes.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import Row, Select, exists, func, or_, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign
from app.core.clock import now
from app.core.models import User, UserRole
from app.core.visibility import viewable_owner_ids
from app.leads.models import Person
from app.mail.inbound import IngestKind, ingest_candidate
from app.mail.models import (
    BounceRecord,
    InboundMessage,
    MailThread,
    OutboxMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.reply_actions import InvalidManualLabelError, apply_manual_label
from app.mail.reply_schemas import ReplyDetail, ReplyListItem, ReplyListResponse, ThreadEntry
from app.mail.simulate import SimulationTargetNotFoundError, build_simulated_candidate
from app.outreach.models import OutreachMessage

# The two categories the app sets itself; the rep must label these (D-094).
NEEDS_ATTENTION_CATEGORIES: Final = (ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED)


class ReplyNotFoundError(Exception):
    """No such classified reply, or the actor may not see it or act on it."""


class ReplyNotRelabelableError(Exception):
    """Only an unclear or unclassified reply can be relabeled (M6-A7 decision 3)."""


class SimulationNotSentError(Exception):
    """The chosen queue row has no sent email yet, so there is nothing to answer."""


class SimulationNotStoredError(Exception):
    """The fake reply was not stored as a new reply (it was dropped or already existed)."""


@dataclass(frozen=True, slots=True)
class ReplyFilters:
    """Optional list filters (M6-A7 decision 7)."""

    campaign_id: uuid.UUID | None = None
    category: ReplyCategory | None = None
    handled: bool | None = None
    needs_attention: bool | None = None


def _is_privileged(actor: User) -> bool:
    """Managers and admins read every reply (read-only)."""
    return actor.role in (UserRole.MANAGER, UserRole.ADMIN)


def _base_query(actor: User) -> Select[Any]:
    """Classified replies joined to their thread, campaign and lead, limited to what is visible.

    Inner join on the classification hides untriaged replies; bounce notices have no
    classification, so they never match either.
    """
    query = (
        select(
            InboundMessage,
            ReplyClassification,
            MailThread,
            Campaign.name,
            Campaign.owner_id,
            Person.first_name,
            Person.last_name,
            Person.owner_id,
        )
        .join(ReplyClassification, ReplyClassification.inbound_message_id == InboundMessage.id)
        .join(MailThread, MailThread.id == InboundMessage.thread_id)
        .join(Campaign, Campaign.id == MailThread.campaign_id)
        .join(Person, Person.id == MailThread.person_id)
    )
    if not _is_privileged(actor):
        # A lead owner must see the reply they are asked to act on (decision 2).
        query = query.where(
            or_(Campaign.owner_id.in_(viewable_owner_ids(actor)), Person.owner_id == actor.id)
        )
    return query


def _can_act(actor: User, campaign_owner_id: uuid.UUID, lead_owner_id: uuid.UUID | None) -> bool:
    """True for the campaign owner or the lead owner, who must also be a rep (HANDLE_REPLY)."""
    return actor.role is UserRole.REP and actor.id in (campaign_owner_id, lead_owner_id)


def _to_item(row: Row[Any]) -> ReplyListItem:
    """Map one joined row to a list item."""
    inbound, classification, thread, campaign_name, _, first_name, last_name, _ = row
    return ReplyListItem(
        reply_id=inbound.id,
        campaign_id=thread.campaign_id,
        campaign_name=campaign_name,
        lead_name=" ".join(part for part in (first_name, last_name) if part),
        from_address=inbound.from_address,
        subject=inbound.subject,
        category=classification.category,
        method=classification.method.value,
        confidence=None if classification.confidence is None else float(classification.confidence),
        received_at=inbound.received_at,
        handled_at=classification.handled_at,
        needs_attention=classification.category in NEEDS_ATTENTION_CATEGORIES,
        is_simulated=inbound.is_simulated,
    )


def list_replies(
    db: Session, actor: User, filters: ReplyFilters, *, limit: int, offset: int
) -> ReplyListResponse:
    """One page of classified replies, newest first, limited to what the actor may see."""
    query = _base_query(actor)
    if filters.campaign_id is not None:
        query = query.where(MailThread.campaign_id == filters.campaign_id)
    if filters.category is not None:
        query = query.where(ReplyClassification.category == filters.category)
    if filters.handled is not None:
        handled_clause = ReplyClassification.handled_at.is_not(None)
        query = query.where(handled_clause if filters.handled else ~handled_clause)
    if filters.needs_attention is not None:
        attention_clause = ReplyClassification.category.in_(NEEDS_ATTENTION_CATEGORIES)
        query = query.where(attention_clause if filters.needs_attention else ~attention_clause)

    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    rows = db.execute(
        query.order_by(InboundMessage.received_at.desc(), InboundMessage.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return ReplyListResponse(
        items=[_to_item(row) for row in rows], total=total, limit=limit, offset=offset
    )


def _load_row(db: Session, actor: User, reply_id: uuid.UUID) -> Row[Any]:
    """The visible joined row of one reply.

    Raises:
        ReplyNotFoundError: No such classified reply, or the actor may not see it.
    """
    row = db.execute(_base_query(actor).where(InboundMessage.id == reply_id)).one_or_none()
    if row is None:
        raise ReplyNotFoundError
    return row


def _thread_entries(db: Session, thread: MailThread, selected_id: uuid.UUID) -> list[ThreadEntry]:
    """Every sent email and stored reply of the thread as plain text, oldest first."""
    sent = db.execute(
        select(OutboxMessage, OutreachMessage.sent_at)
        .join(OutreachMessage, OutreachMessage.id == OutboxMessage.outreach_message_id)
        .where(OutreachMessage.thread_id == thread.id)
    ).all()
    # Bounce notices are not conversation: leave them out, like the list does.
    replies = db.scalars(
        select(InboundMessage).where(
            InboundMessage.thread_id == thread.id,
            ~exists().where(BounceRecord.inbound_message_id == InboundMessage.id),
        )
    ).all()
    entries = [
        ThreadEntry(
            direction="outbound",
            subject=copy.subject,
            text_body=copy.body_text,
            occurred_at=sent_at or copy.created_at,
            is_selected=False,
        )
        for copy, sent_at in sent
    ]
    entries += [
        ThreadEntry(
            direction="inbound",
            subject=reply.subject,
            text_body=reply.body_text,
            occurred_at=reply.received_at,
            is_selected=reply.id == selected_id,
        )
        for reply in replies
    ]
    return sorted(entries, key=lambda entry: (entry.occurred_at, entry.direction))


def _detail_of(db: Session, actor: User, row: Row[Any]) -> ReplyDetail:
    """Build the detail (list fields, the act flag and the thread) from one joined row."""
    item = _to_item(row)
    return ReplyDetail(
        **item.model_dump(),
        can_act=_can_act(actor, row[4], row[7]),
        thread=_thread_entries(db, row[2], row[0].id),
    )


def get_reply_detail(db: Session, actor: User, reply_id: uuid.UUID) -> ReplyDetail:
    """One reply with the whole conversation.

    Raises:
        ReplyNotFoundError: No such classified reply, or it is another rep's.
    """
    return _detail_of(db, actor, _load_row(db, actor, reply_id))


def _load_actionable(db: Session, actor: User, reply_id: uuid.UUID) -> Row[Any]:
    """The reply row, only when the actor is the campaign owner or the lead owner.

    Raises:
        ReplyNotFoundError: Missing, not visible, or visible read-only (decision 2).
    """
    row = _load_row(db, actor, reply_id)
    if not _can_act(actor, row[4], row[7]):
        raise ReplyNotFoundError
    return row


def mark_handled(
    db: Session, actor: User, reply_id: uuid.UUID, *, ip_address: str | None = None
) -> ReplyDetail:
    """Record that the rep answered the reply in Outlook (D-105), which ends its SLA reminders.

    Repeating the call changes nothing and writes no second audit event (M6-A7 approved
    addition). The caller commits.

    Raises:
        ReplyNotFoundError: No such reply, or the actor is neither campaign nor lead owner.
    """
    row = _load_actionable(db, actor, reply_id)
    classification: ReplyClassification = row[1]
    if classification.handled_at is None:
        classification.handled_at = now()
        classification.handled_by = actor.id
        db.flush()
        record(
            db,
            action=AuditAction.REPLY_HANDLED,
            actor_user_id=actor.id,
            object_type="reply",
            object_id=str(reply_id),
            summary={"category": classification.category.value},
            ip_address=ip_address,
        )
    return _detail_of(db, actor, row)


def relabel(
    db: Session,
    actor: User,
    reply_id: uuid.UUID,
    category: ReplyCategory,
    *,
    ip_address: str | None = None,
) -> ReplyDetail:
    """Give an unclear or unclassified reply one of the six real categories (D-094, D-105).

    Re-runs the reply actions for the new category (stop the sequence, opt out) idempotently
    through `apply_manual_label`. The caller commits.

    Raises:
        InvalidManualLabelError: `category` is unclear or unclassified.
        ReplyNotFoundError: No such reply, or the actor is neither campaign nor lead owner.
        ReplyNotRelabelableError: The reply already has a real category (M6-A7 decision 3).
    """
    if category in NEEDS_ATTENTION_CATEGORIES:
        raise InvalidManualLabelError(category.value)
    row = _load_actionable(db, actor, reply_id)
    previous: ReplyClassification = row[1]
    if previous.category not in NEEDS_ATTENTION_CATEGORIES:
        raise ReplyNotRelabelableError
    previous_category = previous.category
    apply_manual_label(db, actor, row[0], category)
    record(
        db,
        action=AuditAction.REPLY_RELABELED,
        actor_user_id=actor.id,
        object_type="reply",
        object_id=str(reply_id),
        summary={"previous": previous_category.value, "category": category.value},
        ip_address=ip_address,
    )
    return _detail_of(db, actor, _load_row(db, actor, reply_id))


def simulate(
    db: Session,
    actor: User,
    message_id: uuid.UUID,
    body: str,
    subject: str | None,
    *,
    ip_address: str | None = None,
) -> uuid.UUID:
    """Store a fake reply to one sent email through the normal intake (mock sender only).

    Triage is not run here: the route queues it after the commit, like a polled reply (M6-A7
    decision 4). The caller commits.

    Args:
        db: Session of the request.
        actor: The admin simulating (the route enforces SIMULATE_REPLY).
        message_id: The Outbox queue row to answer (as in /outbox).
        body: The reply text.
        subject: Reply subject; defaults to "Re: " plus the email's subject.

    Returns:
        The stored inbound message id.

    Raises:
        SimulationTargetNotFoundError: No such queue row.
        SimulationNotSentError: The email was not sent yet.
        SimulationNotAllowedError: The sender is not the MockSender.
        SimulationNotStoredError: The reply was not stored as a new reply.
    """
    queue_row = db.get(OutreachMessage, message_id)
    if queue_row is None:
        raise SimulationTargetNotFoundError("Outbox email not found")
    copy_id = db.scalar(
        select(OutboxMessage.id).where(OutboxMessage.outreach_message_id == queue_row.id)
    )
    if copy_id is None:
        raise SimulationNotSentError
    candidate = build_simulated_candidate(db, copy_id, body, subject)
    result = ingest_candidate(db, candidate)
    if result.kind is not IngestKind.STORED or result.inbound is None:
        raise SimulationNotStoredError
    record(
        db,
        action=AuditAction.REPLY_SIMULATED,
        actor_user_id=actor.id,
        object_type="reply",
        object_id=str(result.inbound.id),
        summary={"message_id": str(message_id)},
        ip_address=ip_address,
    )
    return result.inbound.id
