"""Mailbox approval routes: pending list, approve, reject, revoke (M7-B3).

Needed so an Admin can decide a Rep's Microsoft connection from `/admin/mailboxes` (M7-B6) and the
Mailbox Approval Gate has someone to open it (plan 11.4). Every route needs `MANAGE_MAILBOXES`
(admin only) and the service re-checks it; handlers are thin wrappers over
`mail/mailbox_approval.py`. Errors are fixed-message answers that never echo input: 404
`mailbox_not_found`, 409 `invalid_transition`, `mailbox_inactive`, `owner_inactive` or
`mailbox_disconnected`, and 422
`note_invalid` (a reject or revoke without a reason, or a note over 500 characters).
"""

import functools
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.mail import mailbox_approval
from app.mail.mailbox_approval import MAX_NOTE_LENGTH, ApprovalView
from app.outreach.mailboxes import (
    DISCONNECTED_MESSAGE,
    MailboxDisconnectedError,
    MailboxNotFoundError,
)
from app.outreach.models import MailboxConnectionStatus

router = APIRouter(prefix="/mailbox-approvals", tags=["mailbox-approvals"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
CONFLICT = 409
UNPROCESSABLE = 422
NOT_FOUND = 404

Db = Annotated[Session, Depends(get_session)]
ApprovalAdmin = Annotated[User, Depends(require_permission(Permission.MANAGE_MAILBOXES))]


class ApprovalProblemResponse(BaseModel):
    """A refused action: a fixed message and a machine-readable code, never the input."""

    detail: str
    code: str


class ApprovalItemResponse(BaseModel):
    """One mailbox connection as the Approvals screen shows it. Never holds credentials."""

    model_config = ConfigDict(from_attributes=True)

    mailbox_id: uuid.UUID
    address: str
    display_name: str | None
    is_active: bool
    connection_status: MailboxConnectionStatus
    owner_id: uuid.UUID | None
    owner_name: str | None
    owner_email: str | None
    connected_at: datetime | None
    approved_by_id: uuid.UUID | None
    approved_at: datetime | None
    status_note: str | None


class ApprovalListResponse(BaseModel):
    """Mailboxes in one connection status, oldest connection first."""

    items: list[ApprovalItemResponse]


class ApproveRequest(BaseModel):
    """Approve: the note is optional."""

    note: str | None = None


class DecisionRequest(BaseModel):
    """Reject or revoke: a reason for the owner is required (1 to 500 characters after trimming)."""

    note: str


APPROVAL_RESPONSES: dict[int | str, dict[str, Any]] = {
    NOT_FOUND: {"model": ApprovalProblemResponse, "description": "No mailbox has that id."},
    CONFLICT: {
        "model": ApprovalProblemResponse,
        "description": "The mailbox is not in a status this action allows, or cannot be approved.",
    },
    UNPROCESSABLE: {"model": ApprovalProblemResponse, "description": "The note breaks a rule."},
}


def _problem(status: int, code: str, detail: str) -> JSONResponse:
    """A fixed-message error body; it never carries input."""
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def _map_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn the service's errors into fixed-message 404, 409 and 422 answers."""

    @functools.wraps(handler)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return handler(*args, **kwargs)
        except MailboxNotFoundError:
            return _problem(NOT_FOUND, "mailbox_not_found", "Mailbox not found")
        except MailboxDisconnectedError:
            return _problem(CONFLICT, "mailbox_disconnected", DISCONNECTED_MESSAGE)
        except mailbox_approval.InvalidTransitionError:
            return _problem(
                CONFLICT, "invalid_transition", "The mailbox is not in a status that allows this"
            )
        except mailbox_approval.MailboxInactiveError:
            return _problem(CONFLICT, "mailbox_inactive", "The mailbox is deactivated")
        except mailbox_approval.OwnerInactiveError:
            return _problem(CONFLICT, "owner_inactive", "The mailbox owner is missing or inactive")
        except mailbox_approval.NoteInvalidError:
            return _problem(
                UNPROCESSABLE,
                "note_invalid",
                f"A reason of 1 to {MAX_NOTE_LENGTH} characters is required",
            )

    return wrapper


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _item(view: ApprovalView) -> ApprovalItemResponse:
    """Map a mailbox and its owner to the response model."""
    mailbox, owner = view.mailbox, view.owner
    return ApprovalItemResponse(
        mailbox_id=mailbox.id,
        address=mailbox.address,
        display_name=mailbox.display_name,
        is_active=mailbox.is_active,
        connection_status=mailbox.connection_status,
        owner_id=mailbox.owner_id,
        owner_name=owner.name if owner else None,
        owner_email=owner.email if owner else None,
        connected_at=mailbox.connected_at,
        approved_by_id=mailbox.approved_by_id,
        approved_at=mailbox.approved_at,
        status_note=mailbox.status_note,
    )


@router.get("", response_model=ApprovalListResponse)
def list_approvals(
    admin: ApprovalAdmin,
    db: Db,
    status: MailboxConnectionStatus = MailboxConnectionStatus.PENDING_APPROVAL,
) -> ApprovalListResponse:
    """Mailboxes in one connection status, pending by default (admin only)."""
    views = mailbox_approval.list_approvals(db, admin, status)
    return ApprovalListResponse(items=[_item(view) for view in views])


@router.post(
    "/{mailbox_id}/approve", response_model=ApprovalItemResponse, responses=APPROVAL_RESPONSES
)
@_map_errors
def approve(
    mailbox_id: uuid.UUID, body: ApproveRequest, request: Request, admin: ApprovalAdmin, db: Db
) -> Any:
    """Approve a pending connection; repeating it changes nothing (admin only)."""
    view = mailbox_approval.approve_mailbox(
        db, admin, mailbox_id, body.note, ip_address=_client_ip(request)
    )
    return _item(view)


@router.post(
    "/{mailbox_id}/reject", response_model=ApprovalItemResponse, responses=APPROVAL_RESPONSES
)
@_map_errors
def reject(
    mailbox_id: uuid.UUID, body: DecisionRequest, request: Request, admin: ApprovalAdmin, db: Db
) -> Any:
    """Reject a pending connection with a reason and delete its token (admin only)."""
    view = mailbox_approval.reject_mailbox(
        db, admin, mailbox_id, body.note, ip_address=_client_ip(request)
    )
    return _item(view)


@router.post(
    "/{mailbox_id}/revoke", response_model=ApprovalItemResponse, responses=APPROVAL_RESPONSES
)
@_map_errors
def revoke(
    mailbox_id: uuid.UUID, body: DecisionRequest, request: Request, admin: ApprovalAdmin, db: Db
) -> Any:
    """Revoke an approved mailbox with a reason: sending stops, token deleted (admin only)."""
    view = mailbox_approval.revoke_mailbox(
        db, admin, mailbox_id, body.note, ip_address=_client_ip(request)
    )
    return _item(view)
