"""Outbox routes under /outbox: the queue list and the as-the-recipient-sees-it view (M5-A6).

Needed so reps (own campaigns) and managers and admins (read-only) can watch what is queued,
why a message waits and what a sent email looked like (D-081, D-083). Thin handlers: the rules
and the role scoping are in outbox.py. Both routes need VIEW_OUTBOX. Errors use fixed messages:
404 unknown message or another rep's, 409 the email was not sent yet.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.content.models import EmailStructureStep
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.mail import outbox
from app.mail.outbox import (
    OutboxCopyNotFoundError,
    OutboxFilters,
    OutboxMessageNotFoundError,
)
from app.mail.schemas import OutboxDetail, OutboxListResponse, OutboxProblemResponse
from app.outreach.models import OutreachMessageStatus

router = APIRouter(prefix="/outbox", tags=["outbox"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
CONFLICT = 409
NOT_FOUND = 404
MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_OUTBOX))]


@router.get("", response_model=OutboxListResponse)
def list_outbox(
    viewer: Viewer,
    db: Db,
    campaign_id: Annotated[uuid.UUID | None, Query()] = None,
    status: Annotated[OutreachMessageStatus | None, Query()] = None,
    step: Annotated[EmailStructureStep | None, Query()] = None,
    date_from: Annotated[date | None, Query(description="UTC day, inclusive.")] = None,
    date_to: Annotated[date | None, Query(description="UTC day, inclusive.")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    """The sending queue with its stored copies: a rep sees own campaigns, others see all."""
    filters = OutboxFilters(
        campaign_id=campaign_id, status=status, step=step, date_from=date_from, date_to=date_to
    )
    return outbox.list_outbox(db, viewer, filters, limit=limit, offset=offset)


@router.get(
    "/{message_id}",
    response_model=OutboxDetail,
    responses={
        NOT_FOUND: {
            "model": OutboxProblemResponse,
            "description": "No such message, or another rep's.",
        },
        CONFLICT: {"model": OutboxProblemResponse, "description": "The email was not sent yet."},
    },
)
def get_outbox_message(message_id: Annotated[uuid.UUID, Path()], viewer: Viewer, db: Db) -> Any:
    """One sent email as the recipient would see it (show the HTML only in a sandboxed iframe)."""
    try:
        return outbox.get_outbox_detail(db, viewer, message_id)
    except OutboxMessageNotFoundError:
        return JSONResponse(
            status_code=NOT_FOUND,
            content={"detail": "Message not found", "code": "message_not_found"},
        )
    except OutboxCopyNotFoundError:
        return JSONResponse(
            status_code=CONFLICT,
            content={"detail": "This email has not been sent yet", "code": "not_sent"},
        )
