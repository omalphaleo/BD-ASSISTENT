"""Opt-out routes under /opt-outs (M3-B1, D-066, D-067).

Needed so any BD user can list and add opt-outs and a manager or admin can remove one with a
reason. Thin handlers: the rules live in compliance.opt_outs. Permissions: VIEW_OPT_OUTS (list),
ADD_OPT_OUT (add, all roles) and REMOVE_OPT_OUT (manager and admin); the service re-checks
them and audits each change. Errors use fixed messages and never echo submitted values.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.compliance import opt_outs
from app.compliance.compliance_schemas import (
    AddOptOutRequest,
    OptOutListResponse,
    OptOutResponse,
    RemoveOptOutRequest,
)
from app.compliance.models import OptOutSource
from app.compliance.opt_outs import (
    OptOutAlreadyRemovedError,
    OptOutEmailError,
    OptOutExistsError,
    OptOutNotFoundError,
    OptOutReasonError,
    OptOutStatus,
)
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/opt-outs", tags=["opt-outs"])

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

NOT_FOUND_DETAIL = "Opt-out not found"
EXISTS_DETAIL = "This address is already opted out."
ALREADY_REMOVED_DETAIL = "This opt-out was already removed."
EMAIL_DETAIL = "Enter a valid email address."
REASON_DETAIL = "A reason is required."

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_OPT_OUTS))]
Adder = Annotated[User, Depends(require_permission(Permission.ADD_OPT_OUT))]
Remover = Annotated[User, Depends(require_permission(Permission.REMOVE_OPT_OUT))]
Address = Annotated[str | None, Query(max_length=320, description="Text inside the address")]
Reason = Annotated[str | None, Query(max_length=255, description="Text inside the reason")]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Offset = Annotated[int, Query(ge=0)]


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _error(status_code: int, detail: str) -> JSONResponse:
    """A fixed-message error body."""
    return JSONResponse(status_code=status_code, content={"detail": detail})


@router.get("", response_model=OptOutListResponse)
def list_opt_outs(
    actor: Viewer,
    db: Db,
    search: Address = None,
    reason: Reason = None,
    source: OptOutSource | None = None,
    status: OptOutStatus = OptOutStatus.ACTIVE,
    created_from: date | None = None,
    created_to: date | None = None,
    limit: Limit = DEFAULT_PAGE_SIZE,
    offset: Offset = 0,
) -> Any:
    """List opt-outs, newest first; by default only those still in force."""
    rows, total = opt_outs.list_opt_outs(
        db,
        actor,
        search=search,
        reason=reason,
        source=source,
        status=status,
        created_from=created_from,
        created_to=created_to,
        limit=limit,
        offset=offset,
    )
    return OptOutListResponse(
        items=[OptOutResponse.from_row(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=OptOutResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        409: {"description": "The address is already opted out."},
        422: {"description": "The address is not a valid email."},
    },
)
def add_opt_out(body: AddOptOutRequest, request: Request, actor: Adder, db: Db) -> Any:
    """Add a manual opt-out; the address is stored lowercase."""
    try:
        row = opt_outs.add_opt_out(
            db, actor, email=body.email, reason=body.reason, ip_address=_client_ip(request)
        )
    except OptOutEmailError:
        return _error(422, EMAIL_DETAIL)
    except OptOutExistsError:
        return _error(status.HTTP_409_CONFLICT, EXISTS_DETAIL)
    return OptOutResponse.from_row(row)


@router.post(
    "/{opt_out_id}/remove",
    response_model=OptOutResponse,
    responses={
        404: {"description": "No such opt-out."},
        409: {"description": "The opt-out was already removed."},
        422: {"description": "A reason is required."},
    },
)
def remove_opt_out(
    opt_out_id: uuid.UUID, body: RemoveOptOutRequest, request: Request, actor: Remover, db: Db
) -> Any:
    """Remove an opt-out (soft): the row stays with who, when and why."""
    try:
        row = opt_outs.remove_opt_out(
            db, actor, opt_out_id, reason=body.reason, ip_address=_client_ip(request)
        )
    except OptOutReasonError:
        return _error(422, REASON_DETAIL)
    except OptOutNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    except OptOutAlreadyRemovedError:
        return _error(status.HTTP_409_CONFLICT, ALREADY_REMOVED_DETAIL)
    return OptOutResponse.from_row(row)
