"""Knowledge item routes under /knowledge-items: list, read, create, edit, approve, retire (M4-A1).

Needed so admins can run the knowledge base lifecycle (D-088) and every BD user can read it
(D-113). Thin handlers: the rules live in content.knowledge. Reading needs VIEW_CONTENT_CONFIG
(every role); writing needs EDIT_CONTENT_CONFIG (admin only), and the service re-checks it.
Errors use fixed messages and never echo what was sent. Owned by workstream W1.
"""

import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.content import knowledge
from app.content.content_schemas import (
    KnowledgeItemCreate,
    KnowledgeItemListResponse,
    KnowledgeItemResponse,
    KnowledgeItemUpdate,
)
from app.content.knowledge import KnowledgeItemNotFoundError, KnowledgeItemStateError
from app.content.models import KnowledgeItemStatus
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/knowledge-items", tags=["knowledge-items"])

NOT_FOUND_DETAIL = "Knowledge item not found"
WRONG_STATE_DETAIL = "The knowledge item's status does not allow this action"

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_CONTENT_CONFIG))]
Editor = Annotated[User, Depends(require_permission(Permission.EDIT_CONTENT_CONFIG))]


def get_embedding_queue() -> Callable[[uuid.UUID], bool]:
    """FastAPI dependency: the function that queues generate_embedding (tests override it)."""
    return knowledge.queue_embedding


EmbeddingQueue = Annotated[Callable[[uuid.UUID], bool], Depends(get_embedding_queue)]


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _not_found() -> JSONResponse:
    """A fixed-message 404."""
    return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": NOT_FOUND_DETAIL})


def _wrong_state() -> JSONResponse:
    """A fixed-message 409 for an action the item's status does not allow."""
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT, content={"detail": WRONG_STATE_DETAIL}
    )


@router.get("", response_model=KnowledgeItemListResponse)
def list_knowledge_items(
    viewer: Viewer, db: Db, item_status: KnowledgeItemStatus | None = None
) -> KnowledgeItemListResponse:
    """List knowledge items, newest first; `item_status` limits the list to one status."""
    return knowledge.list_items(db, viewer, status=item_status)


@router.get(
    "/{item_id}",
    response_model=KnowledgeItemResponse,
    responses={404: {"description": "No such knowledge item."}},
)
def get_knowledge_item(item_id: uuid.UUID, viewer: Viewer, db: Db) -> Any:
    """Return one knowledge item with its embedding status."""
    try:
        return knowledge.get_item(db, viewer, item_id)
    except KnowledgeItemNotFoundError:
        return _not_found()


@router.post("", response_model=KnowledgeItemResponse, status_code=status.HTTP_201_CREATED)
def create_knowledge_item(
    body: KnowledgeItemCreate, request: Request, editor: Editor, db: Db
) -> KnowledgeItemResponse:
    """Save a new knowledge item as a draft (admin only)."""
    return knowledge.create_item(db, editor, body, ip_address=_client_ip(request))


@router.patch(
    "/{item_id}",
    response_model=KnowledgeItemResponse,
    responses={
        404: {"description": "No such knowledge item."},
        409: {"description": "The item is retired."},
    },
)
def update_knowledge_item(
    item_id: uuid.UUID, body: KnowledgeItemUpdate, request: Request, editor: Editor, db: Db
) -> Any:
    """Edit an item; an approved item returns to draft and must be approved again."""
    try:
        return knowledge.update_item(db, editor, item_id, body, ip_address=_client_ip(request))
    except KnowledgeItemNotFoundError:
        return _not_found()
    except KnowledgeItemStateError:
        return _wrong_state()


@router.post(
    "/{item_id}/approve",
    response_model=KnowledgeItemResponse,
    responses={
        404: {"description": "No such knowledge item."},
        409: {"description": "The item is not a draft."},
    },
)
def approve_knowledge_item(
    item_id: uuid.UUID, request: Request, editor: Editor, db: Db, queue: EmbeddingQueue
) -> Any:
    """Approve a draft and queue its embedding job."""
    try:
        return knowledge.approve_item(db, editor, item_id, queue, ip_address=_client_ip(request))
    except KnowledgeItemNotFoundError:
        return _not_found()
    except KnowledgeItemStateError:
        return _wrong_state()


@router.post(
    "/{item_id}/retire",
    response_model=KnowledgeItemResponse,
    responses={
        404: {"description": "No such knowledge item."},
        409: {"description": "The item is already retired."},
    },
)
def retire_knowledge_item(item_id: uuid.UUID, request: Request, editor: Editor, db: Db) -> Any:
    """Retire an item; it leaves retrieval immediately and cannot be restored."""
    try:
        return knowledge.retire_item(db, editor, item_id, ip_address=_client_ip(request))
    except KnowledgeItemNotFoundError:
        return _not_found()
    except KnowledgeItemStateError:
        return _wrong_state()
