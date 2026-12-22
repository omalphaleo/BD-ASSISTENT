"""Permanent deletion of a knowledge source (T-616).

Needed because retiring a source only hides it; an admin also needs to remove a source, its
extracted text and its proof points from the database for good (a wrong upload, a confidential
file). Kept in its own module so knowledge_sources.py stays focused on adding and retiring. The
API route is a thin wrapper around delete_source().

Rules: refused while the source is in progress; everything runs in ONE transaction; chunks,
candidates and pages go with the source through the database's ON DELETE CASCADE. Approved
knowledge items made from the source stay approved and in use (they have no link back to the
source, so nothing needs detaching), unless the admin asks for them to be deleted: then each is
deleted with its embedding, except those that a campaign sequence references (the sequence keeps
the item's id in `knowledge_item_ids`), which are retired instead so existing drafts stay
checkable. The stored file is removed after the commit, best effort. Rejection memory is lost for
the deleted source's candidates, so the same sentences can be proposed again if the material is
added anew. The audit row keeps ids and counts only and is never deleted.
"""

import logging
import uuid

from sqlalchemy import bindparam, delete, func, select, text
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.content.knowledge import retire_in_place
from app.content.knowledge_source_schemas import SourceDeleteResponse
from app.content.knowledge_sources import (
    AUDIT_OBJECT_TYPE,
    SourceNotFoundError,
    SourceStateError,
)
from app.content.models import (
    CandidateReviewState,
    KnowledgeCandidate,
    KnowledgeChunk,
    KnowledgeItem,
    KnowledgeItemStatus,
    KnowledgeSource,
    KnowledgeSourcePage,
    KnowledgeSourceStatus,
)
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.imports.errors import StorageError
from app.imports.storage import FileStorage

logger = logging.getLogger(__name__)

# Statuses in which the worker may still be using the source.
IN_PROGRESS = (
    KnowledgeSourceStatus.UPLOADED,
    KnowledgeSourceStatus.EXTRACTING,
    KnowledgeSourceStatus.CHUNKED,
)

# Ids that campaign sequences cite, picked out of the JSONB list `knowledge_item_ids`. The CASE
# keeps rows whose value is NULL or not a list from raising inside jsonb_array_elements_text.
USED_ITEM_IDS_SQL = text(
    """
    SELECT DISTINCT cited.item_id
    FROM email_sequences,
         jsonb_array_elements_text(
             CASE WHEN jsonb_typeof(email_sequences.knowledge_item_ids) = 'array'
                  THEN email_sequences.knowledge_item_ids ELSE '[]'::jsonb END
         ) AS cited(item_id)
    WHERE cited.item_id IN :ids
    """
).bindparams(bindparam("ids", expanding=True))


class SourceBusyError(SourceStateError):
    """The source is still being processed, so it cannot be deleted yet."""


def _item_ids_used_by_campaigns(db: Session, item_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The given knowledge item ids that at least one campaign sequence references."""
    if not item_ids:
        return set()
    rows = db.execute(USED_ITEM_IDS_SQL, {"ids": [str(item_id) for item_id in item_ids]})
    return {uuid.UUID(row[0]) for row in rows}


def _count(db: Session, model: type, source_id: uuid.UUID) -> int:
    """How many rows of a source-owned table belong to the source."""
    return (
        db.scalar(
            select(func.count())
            .select_from(model)
            .where(model.source_id == source_id)  # type: ignore[attr-defined]
        )
        or 0
    )


def _handle_approved_items(
    db: Session, actor: User, source_id: uuid.UUID, ip_address: str | None
) -> tuple[int, int]:
    """Delete or retire the approved items made from the source; returns (deleted, retired).

    Items that campaigns reference are retired (kept, so their drafts stay valid); the rest are
    deleted and their embeddings and profile links go with them (ON DELETE CASCADE).
    """
    items = list(
        db.scalars(
            select(KnowledgeItem)
            .join(KnowledgeCandidate, KnowledgeCandidate.knowledge_item_id == KnowledgeItem.id)
            .where(
                KnowledgeCandidate.source_id == source_id,
                KnowledgeCandidate.review_state == CandidateReviewState.APPROVED,
            )
            .with_for_update()
        ).all()
    )
    used = _item_ids_used_by_campaigns(db, [item.id for item in items])
    deleted = retired = 0
    for item in items:
        if item.id in used:
            if item.status is not KnowledgeItemStatus.RETIRED:
                retire_in_place(db, actor, item, ip_address=ip_address)
                retired += 1
        else:
            db.delete(item)
            deleted += 1
    db.flush()
    return deleted, retired


def delete_source(
    db: Session,
    actor: User,
    source_id: uuid.UUID,
    *,
    delete_approved_items: bool,
    storage: FileStorage,
    ip_address: str | None = None,
) -> SourceDeleteResponse:
    """Permanently delete a source and everything derived from it (admin only; final).

    Args:
        db: session; this function commits.
        actor: the signed-in user; must hold EDIT_CONTENT_CONFIG.
        source_id: the source to delete (retired and failed sources included).
        delete_approved_items: also delete the approved items made from it (those used by a
            campaign are retired instead); false leaves them approved and in use.
        storage: the document store; the uploaded file is removed after the commit.
        ip_address: client address for the audit row.

    Returns:
        Counts of what was deleted and retired.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        SourceNotFoundError: no source has this ID.
        SourceBusyError: the source is uploaded, extracting or chunked (in progress).
    """
    if not has_permission(actor, Permission.EDIT_CONTENT_CONFIG):
        raise PermissionDeniedError
    source = db.execute(
        select(KnowledgeSource).where(KnowledgeSource.id == source_id).with_for_update()
    ).scalar_one_or_none()
    if source is None:
        raise SourceNotFoundError
    if source.status in IN_PROGRESS:
        raise SourceBusyError
    counts = {
        "chunks_deleted": _count(db, KnowledgeChunk, source.id),
        "candidates_deleted": _count(db, KnowledgeCandidate, source.id),
        "pages_deleted": _count(db, KnowledgeSourcePage, source.id),
    }
    items_deleted = items_retired = 0
    if delete_approved_items:
        items_deleted, items_retired = _handle_approved_items(db, actor, source.id, ip_address)
    stored_key = source.storage_key
    # The audit row is written first, in the same transaction; ids and counts only (no name, no
    # text), like kb_source.created. The row outlives the source.
    record(
        db,
        action=AuditAction.KB_SOURCE_DELETED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(source.id),
        summary={
            "source_type": source.source_type.value,
            **counts,
            "delete_approved_items": delete_approved_items,
            "items_deleted": items_deleted,
            "items_retired": items_retired,
        },
        ip_address=ip_address,
    )
    # Chunks, candidates and pages go through ON DELETE CASCADE of their source foreign keys.
    db.execute(delete(KnowledgeSource).where(KnowledgeSource.id == source.id))
    db.commit()
    _remove_file(storage, stored_key)
    return SourceDeleteResponse(
        **counts, items_deleted=items_deleted, items_retired=items_retired
    )


def _remove_file(storage: FileStorage, key: str | None) -> None:
    """Delete the stored upload after the commit; a failure is logged (never the name) only."""
    if key is None:
        return
    try:
        storage.delete(key)
    except StorageError:
        logger.warning("could not delete a knowledge file after the source was deleted")
