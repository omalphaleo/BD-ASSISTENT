"""Knowledge base service: create, edit, approve and retire items (M4-A1, D-088, D-113).

Needed because only approved text may reach the AI, so every state change and its audit row must
live in one place that the routes in knowledge_api.py only call. Rules kept here: an item starts
as a draft; approving it queues the embedding job by task name (this module may not import `ai`,
which sits above `content`); editing an approved item returns it to draft and drops its vector
(M4-A1 decision 1); a retired item is final. Every call re-checks the actor's permission, and
audit rows hold ids, field names and statuses, never item text.
"""

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Callable, Mapping

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.content.content_schemas import (
    EmbeddingStatus,
    KnowledgeItemCreate,
    KnowledgeItemListResponse,
    KnowledgeItemResponse,
    KnowledgeItemUpdate,
)
from app.content.models import (
    IndustryProfileKey,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
    SizeProfileKey,
)
from app.core.clock import now
from app.core.models import Setting, User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.worker import app as worker_app

logger = logging.getLogger(__name__)

AUDIT_OBJECT_TYPE = "knowledge_item"

# The settings row that names the embedding model, and the model used when it is missing
# (M4-A1 decision 4: same pattern as the NL search model, no row seeded in A1). The key mirrors
# app.ai.contracts.SETTING_EMBEDDING_MODEL; a test fails if the two differ.
EMBEDDING_MODEL_SETTING_KEY = "ai.embedding_model"
DEFAULT_EMBEDDING_MODEL = "gemini-embedding-001"

# The task `ai.tasks.generate_embedding` is registered under. Mirrored here (not imported)
# because content never imports ai; a test fails if this and app.ai.tasks ever differ.
GENERATE_EMBEDDING_TASK_NAME = "ai.generate_embedding"

# Queues the embedding job for one item; False means a job for it is already waiting.
EmbeddingQueue = Callable[[uuid.UUID], bool]


class KnowledgeItemNotFoundError(Exception):
    """No knowledge item has this ID."""


class KnowledgeItemStateError(Exception):
    """The item's status does not allow the action (for example approving a retired item)."""


def content_hash(body: str) -> str:
    """Return the SHA-256 hex digest of the item body (the stored `content_hash`)."""
    return hashlib.sha256(body.encode()).hexdigest()


def embedding_input(item: KnowledgeItem) -> str:
    """The text that is embedded: the title and the body.

    The title is included because it names the offering ("Salesforce migration") and carries
    meaning the body may not repeat. Editing the title of an approved item also returns it to
    draft, so a stored vector can never describe an older title.
    """
    return f"{item.title}\n\n{item.body}"


def read_embedding_model(db: Session) -> str:
    """Return the embedding model name from Settings, or the default when missing or unusable."""
    value = db.execute(
        select(Setting.value).where(Setting.key == EMBEDDING_MODEL_SETTING_KEY)
    ).scalar_one_or_none()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return DEFAULT_EMBEDDING_MODEL


def embedding_queueing_lock(item_id: uuid.UUID) -> str:
    """The queueing lock that allows one waiting embedding job per item."""
    return f"embedding:{item_id}"


async def _defer_embedding(item_id: uuid.UUID) -> bool:
    """Queue `ai.generate_embedding` by name, with one waiting job per item.

    Returns:
        True if queued, False if a job for this item is already waiting.
    """
    async with worker_app.open_async():
        try:
            await worker_app.configure_task(
                name=GENERATE_EMBEDDING_TASK_NAME,
                queueing_lock=embedding_queueing_lock(item_id),
            ).defer_async(item_id=str(item_id))
        except AlreadyEnqueued:
            return False
    return True


def queue_embedding(item_id: uuid.UUID) -> bool:
    """Queue the embedding job from synchronous code (a route handler in a worker thread)."""
    return asyncio.run(_defer_embedding(item_id))


def _require(actor: User, permission: Permission) -> None:
    """Re-check a capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def _load(db: Session, item_id: uuid.UUID) -> KnowledgeItem:
    """Load one item, locked for update so a concurrent edit and approval cannot interleave.

    Raises:
        KnowledgeItemNotFoundError: no item has this ID.
    """
    item = db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id).with_for_update()
    ).scalar_one_or_none()
    if item is None:
        raise KnowledgeItemNotFoundError
    return item


def _embedding_status(
    item: KnowledgeItem, embedding: KnowledgeEmbedding | None, model: str
) -> EmbeddingStatus | None:
    """Work out an approved item's embedding status; None for drafts and retired items."""
    if item.status is not KnowledgeItemStatus.APPROVED:
        return None
    if embedding is not None:
        current = embedding.content_hash == item.content_hash and embedding.model_name == model
        return EmbeddingStatus.EMBEDDED if current else EmbeddingStatus.STALE
    return EmbeddingStatus.FAILED if item.embedding_failed_at else EmbeddingStatus.PENDING


def _to_response(
    item: KnowledgeItem, embedding: KnowledgeEmbedding | None, model: str
) -> KnowledgeItemResponse:
    """Build the response for one item from its row, its embedding row (if any) and the model."""
    return KnowledgeItemResponse(
        id=item.id,
        type=item.type,
        title=item.title,
        body=item.body,
        status=item.status,
        size_tags=[SizeProfileKey(tag) for tag in item.size_tags],
        industry_tags=[IndustryProfileKey(tag) for tag in item.industry_tags],
        embedding_status=_embedding_status(item, embedding, model),
        embedding_error_class=item.embedding_error_class,
        created_by=item.created_by,
        approved_by=item.approved_by,
        approved_at=item.approved_at,
        retired_at=item.retired_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _respond(db: Session, item: KnowledgeItem) -> KnowledgeItemResponse:
    """Response for a single item (loads its embedding row and the configured model)."""
    embedding = db.execute(
        select(KnowledgeEmbedding).where(KnowledgeEmbedding.knowledge_item_id == item.id)
    ).scalar_one_or_none()
    return _to_response(item, embedding, read_embedding_model(db))


def _audit(
    db: Session,
    action: AuditAction,
    actor: User,
    item: KnowledgeItem,
    ip_address: str | None,
    summary: Mapping[str, object],
) -> None:
    """Write one audit row: the item ID plus ids, field names and statuses, never its text."""
    record(
        db,
        action=action,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(item.id),
        summary=summary,
        ip_address=ip_address,
    )


def list_items(
    db: Session, actor: User, *, status: KnowledgeItemStatus | None = None
) -> KnowledgeItemListResponse:
    """List knowledge items, newest first, optionally only one status (every role may read).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    _require(actor, Permission.VIEW_CONTENT_CONFIG)
    query = select(KnowledgeItem).order_by(KnowledgeItem.created_at.desc(), KnowledgeItem.id)
    if status is not None:
        query = query.where(KnowledgeItem.status == status)
    items = list(db.scalars(query))
    embeddings = {
        row.knowledge_item_id: row
        for row in db.scalars(
            select(KnowledgeEmbedding).where(
                KnowledgeEmbedding.knowledge_item_id.in_([item.id for item in items])
            )
        )
    }
    model = read_embedding_model(db)
    return KnowledgeItemListResponse(
        items=[_to_response(item, embeddings.get(item.id), model) for item in items],
        total=len(items),
    )


def get_item(db: Session, actor: User, item_id: uuid.UUID) -> KnowledgeItemResponse:
    """Return one item (every role may read).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        KnowledgeItemNotFoundError: no item has this ID.
    """
    _require(actor, Permission.VIEW_CONTENT_CONFIG)
    item = db.get(KnowledgeItem, item_id)
    if item is None:
        raise KnowledgeItemNotFoundError
    return _respond(db, item)


def create_item(
    db: Session, actor: User, data: KnowledgeItemCreate, *, ip_address: str | None = None
) -> KnowledgeItemResponse:
    """Save a new item as a draft (admin only). Nothing is embedded until it is approved.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    item = KnowledgeItem(
        type=data.type,
        title=data.title,
        body=data.body,
        status=KnowledgeItemStatus.DRAFT,
        content_hash=content_hash(data.body),
        # dict.fromkeys drops repeated tags but keeps the order they were given in.
        size_tags=list(dict.fromkeys(tag.value for tag in data.size_tags)),
        industry_tags=list(dict.fromkeys(tag.value for tag in data.industry_tags)),
        created_by=actor.id,
    )
    db.add(item)
    db.flush()
    _audit(db, AuditAction.KB_ITEM_CREATED, actor, item, ip_address, {"type": item.type.value})
    db.commit()
    return _respond(db, item)


def update_item(
    db: Session,
    actor: User,
    item_id: uuid.UUID,
    data: KnowledgeItemUpdate,
    *,
    ip_address: str | None = None,
) -> KnowledgeItemResponse:
    """Change an item's title, body or tags (admin only).

    Editing an approved item returns it to draft and deletes its embedding, so the changed text
    must be approved again before the AI can use it (M4-A1 decision 1, D-088). Nothing is
    written or audited when the request changes nothing.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        KnowledgeItemNotFoundError: no item has this ID.
        KnowledgeItemStateError: the item is retired (retired is final).
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    item = _load(db, item_id)
    if item.status is KnowledgeItemStatus.RETIRED:
        raise KnowledgeItemStateError

    changed: list[str] = []
    if data.title is not None and data.title != item.title:
        item.title = data.title
        changed.append("title")
    if data.body is not None and data.body != item.body:
        item.body = data.body
        item.content_hash = content_hash(data.body)
        changed.append("body")
    if data.size_tags is not None:
        tags = list(dict.fromkeys(tag.value for tag in data.size_tags))
        if tags != item.size_tags:
            item.size_tags = tags
            changed.append("size_tags")
    if data.industry_tags is not None:
        tags = list(dict.fromkeys(tag.value for tag in data.industry_tags))
        if tags != item.industry_tags:
            item.industry_tags = tags
            changed.append("industry_tags")
    if not changed:
        return _respond(db, item)

    returned_to_draft = item.status is KnowledgeItemStatus.APPROVED
    if returned_to_draft:
        # The changed text is not approved yet, so it must leave retrieval at once.
        item.status = KnowledgeItemStatus.DRAFT
        item.approved_at = None
        item.approved_by = None
        db.execute(
            delete(KnowledgeEmbedding).where(KnowledgeEmbedding.knowledge_item_id == item.id)
        )
    item.embedding_failed_at = None
    item.embedding_error_class = None
    db.flush()
    _audit(
        db,
        AuditAction.KB_ITEM_UPDATED,
        actor,
        item,
        ip_address,
        {"changed_fields": sorted(changed), "returned_to_draft": returned_to_draft},
    )
    db.commit()
    return _respond(db, item)


def approve_item(
    db: Session,
    actor: User,
    item_id: uuid.UUID,
    queue: EmbeddingQueue,
    *,
    ip_address: str | None = None,
) -> KnowledgeItemResponse:
    """Approve a draft and queue its embedding job (admin only).

    The approval is committed first and the job queued after, so the job never sees a draft. The
    item is not retrievable until the job has stored its vector (D-088).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        KnowledgeItemNotFoundError: no item has this ID.
        KnowledgeItemStateError: the item is not a draft.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    item = _load(db, item_id)
    if item.status is not KnowledgeItemStatus.DRAFT:
        raise KnowledgeItemStateError
    item.status = KnowledgeItemStatus.APPROVED
    item.approved_by = actor.id
    item.approved_at = now()
    item.embedding_failed_at = None
    item.embedding_error_class = None
    db.flush()
    _audit(db, AuditAction.KB_ITEM_APPROVED, actor, item, ip_address, {"from_status": "draft"})
    db.commit()
    if not queue(item.id):
        # A job for this item is already waiting; it will pick up the approved item.
        logger.info("embedding job already queued item_id=%s", item.id)
    return _respond(db, item)


def retire_item(
    db: Session, actor: User, item_id: uuid.UUID, *, ip_address: str | None = None
) -> KnowledgeItemResponse:
    """Retire an item so the AI never sees it again (admin only; retired is final).

    A draft may be retired too, which is how an unwanted draft is discarded. The item keeps its
    row and history; retrieval looks at the status, so it drops out immediately.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        KnowledgeItemNotFoundError: no item has this ID.
        KnowledgeItemStateError: the item is already retired.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    item = _load(db, item_id)
    if item.status is KnowledgeItemStatus.RETIRED:
        raise KnowledgeItemStateError
    from_status = item.status.value
    item.status = KnowledgeItemStatus.RETIRED
    item.retired_at = now()
    db.flush()
    _audit(db, AuditAction.KB_ITEM_RETIRED, actor, item, ip_address, {"from_status": from_status})
    db.commit()
    return _respond(db, item)
