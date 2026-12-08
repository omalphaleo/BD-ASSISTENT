"""Sequence review routes under /sequences: view, edit, regenerate, approve, reject, undo (M4-B4).

Needed so the rep can work through drafted sequences and a manager or admin can follow them
read-only. Thin handlers: every rule lives in campaigns.review. Reading needs VIEW_CAMPAIGNS (a
rep sees own sequences, a manager or admin all), editing and regenerating need EDIT_DRAFT and
approving, rejecting, undoing and bulk approving need APPROVE_DRAFT (both reps only); ownership
is checked again in the service. Errors use fixed messages and never echo input.
Owned by workstream W2.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.ai.adapter import AiInvalidOutputError, AiUnavailableError
from app.ai.contracts import DraftingEngine
from app.campaigns import review
from app.campaigns.models import SequenceStatus, ValidatorCheck
from app.campaigns.review import (
    ApprovalBlockedError,
    CheckNotIgnorableError,
    DraftNotFoundError,
    DraftsNotSignedOffError,
    NotApprovedError,
    NotRejectedError,
    RegenerateQueue,
    SectionNotEditableError,
    SequenceNotFoundError,
    SequenceNotReviewableError,
    UndoAfterStartError,
)
from app.campaigns.review_schemas import (
    BulkApproveRequest,
    BulkApproveResponse,
    EditEmailRequest,
    EmailAiAssistRequest,
    EmailAiAssistResponse,
    IgnoreCheckRequest,
    RegenerateRequest,
    SequenceDetail,
    SequenceListResponse,
)
from app.campaigns.tasks import queue_draft_sequences
from app.campaigns.wiring import get_drafting_engine
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/sequences", tags=["sequences"])

UNPROCESSABLE = 422  # a number, as in campaigns/api.py: the named constant is deprecated
CONFLICT = 409
NOT_FOUND = 404
SEQUENCE_NOT_FOUND = "Sequence not found"
EMAIL_NOT_FOUND = "Email not found"
NOT_REVIEWABLE = "The sequence cannot be changed in its current state"
APPROVAL_BLOCKED = "A check failed, so the sequence cannot be approved"
NOT_APPROVED = "The sequence is not approved"
NOT_REJECTED = "The sequence is not cancelled"
NOT_SIGNED_OFF = "An admin must approve the drafts first"
UNDO_AFTER_START = "The campaign has started sending, so the approval cannot be undone"
SECTION_NOT_EDITABLE = "Only the AI-written sections of this email can be edited"
CHECK_NOT_IGNORABLE = "This check cannot be ignored"
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
BAD_GATEWAY = 502
SERVICE_UNAVAILABLE = 503
AI_UNAVAILABLE_MESSAGE = "AI assistant is unavailable right now. You can still edit manually."
AI_UNUSABLE_MESSAGE = "The AI answer could not be used. Try rephrasing your request."

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_CAMPAIGNS))]
Editor = Annotated[User, Depends(require_permission(Permission.EDIT_DRAFT))]
Approver = Annotated[User, Depends(require_permission(Permission.APPROVE_DRAFT))]
SequenceId = Annotated[uuid.UUID, Path()]


def get_review_engine() -> DraftingEngine:
    """FastAPI dependency: the drafting engine (a stub until M4-B6; tests override it)."""
    return get_drafting_engine()


def get_regenerate_queue() -> RegenerateQueue:
    """FastAPI dependency: queues the draft job with the rep's feedback (tests override it)."""
    return queue_draft_sequences


Engine = Annotated[DraftingEngine, Depends(get_review_engine)]
Queue = Annotated[RegenerateQueue, Depends(get_regenerate_queue)]


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _error(status_code: int, detail: str) -> JSONResponse:
    """A fixed-message error body."""
    return JSONResponse(status_code=status_code, content={"detail": detail})


_ACTION_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Not the campaign's owner (a manager or admin is read-only)."},
    404: {"description": "No such sequence, or another rep's."},
    409: {"description": "The sequence is not in a state this action needs."},
}


@router.get("", response_model=SequenceListResponse)
def list_sequences(
    viewer: Viewer,
    db: Db,
    campaign_id: uuid.UUID | None = None,
    status: SequenceStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SequenceListResponse:
    """The review queue: own sequences for a rep, all of them (read-only) for a manager or admin."""
    return review.list_sequences(
        db, viewer, campaign_id=campaign_id, status=status, limit=limit, offset=offset
    )


@router.post(
    "/bulk-approve",
    response_model=BulkApproveResponse,
    responses={403: _ACTION_RESPONSES[403]},
)
def bulk_approve(
    body: BulkApproveRequest, request: Request, approver: Approver, db: Db, engine: Engine
) -> BulkApproveResponse:
    """Approve the clean sequences among those listed; the response says which were left out."""
    return review.bulk_approve(
        db, approver, body.sequence_ids, engine, ip_address=_client_ip(request)
    )


@router.get(
    "/{sequence_id}",
    response_model=SequenceDetail,
    responses={404: _ACTION_RESPONSES[404]},
)
def get_sequence(sequence_id: SequenceId, viewer: Viewer, db: Db) -> Any:
    """One sequence with its three emails, check results and applied guidance."""
    try:
        return review.get_sequence(db, viewer, sequence_id)
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)


@router.patch(
    "/{sequence_id}/emails/{step}",
    response_model=SequenceDetail,
    responses={**_ACTION_RESPONSES, 422: {"description": "A fixed or unknown section."}},
)
def edit_email(
    sequence_id: SequenceId,
    step: Annotated[int, Path(ge=1, le=3)],
    body: EditEmailRequest,
    request: Request,
    editor: Editor,
    db: Db,
    engine: Engine,
) -> Any:
    """Change AI sections of one email; the text is rebuilt and the checks run again."""
    try:
        return review.edit_email(
            db,
            editor,
            sequence_id,
            step,
            body.ai_sections,
            engine,
            ip_address=_client_ip(request),
        )
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except DraftNotFoundError:
        return _error(NOT_FOUND, EMAIL_NOT_FOUND)
    except SequenceNotReviewableError:
        return _error(CONFLICT, NOT_REVIEWABLE)
    except SectionNotEditableError:
        return _error(UNPROCESSABLE, SECTION_NOT_EDITABLE)


@router.put(
    "/{sequence_id}/emails/{step}/checks/{check}/ignore",
    response_model=SequenceDetail,
    responses={**_ACTION_RESPONSES, 422: {"description": "A hard-blocking or passing check."}},
)
def set_check_ignored(
    sequence_id: SequenceId,
    step: Annotated[int, Path(ge=1, le=3)],
    check: ValidatorCheck,
    body: IgnoreCheckRequest,
    request: Request,
    editor: Editor,
    db: Db,
) -> Any:
    """Ignore or restore one failed check; checks 1 and 9 can never be ignored (T-347)."""
    try:
        return review.set_check_ignored(
            db,
            editor,
            sequence_id,
            step,
            check,
            body.ignored,
            ip_address=_client_ip(request),
        )
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except DraftNotFoundError:
        return _error(NOT_FOUND, EMAIL_NOT_FOUND)
    except SequenceNotReviewableError:
        return _error(CONFLICT, NOT_REVIEWABLE)
    except CheckNotIgnorableError:
        return _error(UNPROCESSABLE, CHECK_NOT_IGNORABLE)


@router.post(
    "/{sequence_id}/emails/{step}/ai-assist",
    response_model=EmailAiAssistResponse,
    responses={
        **_ACTION_RESPONSES,
        422: {"description": "A fixed or unknown section."},
        502: {"description": "The AI answered, but not in a usable format."},
        503: {"description": "AI is not configured, or did not answer."},
    },
)
def assist_email(
    sequence_id: SequenceId,
    step: Annotated[int, Path(ge=1, le=3)],
    body: EmailAiAssistRequest,
    editor: Editor,
    db: Db,
    engine: Engine,
) -> Any:
    """Suggest AI edits for selected fields of one email; nothing is saved until PATCH."""
    try:
        return review.assist_email(db, editor, sequence_id, step, body, engine)
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except DraftNotFoundError:
        return _error(NOT_FOUND, EMAIL_NOT_FOUND)
    except SequenceNotReviewableError:
        return _error(CONFLICT, NOT_REVIEWABLE)
    except SectionNotEditableError:
        return _error(UNPROCESSABLE, SECTION_NOT_EDITABLE)
    except AiUnavailableError:
        return _error(SERVICE_UNAVAILABLE, AI_UNAVAILABLE_MESSAGE)
    except AiInvalidOutputError:
        return _error(BAD_GATEWAY, AI_UNUSABLE_MESSAGE)


@router.post(
    "/{sequence_id}/regenerate",
    response_model=SequenceDetail,
    responses=_ACTION_RESPONSES,
)
def regenerate_sequence(
    sequence_id: SequenceId,
    request: Request,
    editor: Editor,
    db: Db,
    queue: Queue,
    body: RegenerateRequest | None = None,
) -> Any:
    """Write the sequence again (optionally with guidance); today's text stays in the history."""
    try:
        return review.regenerate_sequence(
            db,
            editor,
            sequence_id,
            body.feedback if body else None,
            queue,
            ip_address=_client_ip(request),
        )
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except SequenceNotReviewableError:
        return _error(CONFLICT, NOT_REVIEWABLE)


@router.post(
    "/{sequence_id}/approve",
    response_model=SequenceDetail,
    responses=_ACTION_RESPONSES,
)
def approve_sequence(
    sequence_id: SequenceId, request: Request, approver: Approver, db: Db, engine: Engine
) -> Any:
    """Approve one sequence after the checks run again; a failed check blocks it."""
    try:
        return review.approve_sequence(
            db, approver, sequence_id, engine, ip_address=_client_ip(request)
        )
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except SequenceNotReviewableError:
        return _error(CONFLICT, NOT_REVIEWABLE)
    except DraftsNotSignedOffError:
        return _error(CONFLICT, NOT_SIGNED_OFF)
    except ApprovalBlockedError:
        return _error(CONFLICT, APPROVAL_BLOCKED)


@router.post(
    "/{sequence_id}/reject",
    response_model=SequenceDetail,
    responses=_ACTION_RESPONSES,
)
def reject_sequence(sequence_id: SequenceId, request: Request, approver: Approver, db: Db) -> Any:
    """Reject a sequence; nothing is drafted or sent for that lead from it."""
    try:
        return review.reject_sequence(db, approver, sequence_id, ip_address=_client_ip(request))
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except SequenceNotReviewableError:
        return _error(CONFLICT, NOT_REVIEWABLE)


@router.post(
    "/{sequence_id}/undo-rejection",
    response_model=SequenceDetail,
    responses=_ACTION_RESPONSES,
)
def undo_rejection(sequence_id: SequenceId, request: Request, approver: Approver, db: Db) -> Any:
    """Take a cancel back; refused (409) once the campaign has started sending (T-351)."""
    try:
        return review.undo_rejection(db, approver, sequence_id, ip_address=_client_ip(request))
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except NotRejectedError:
        return _error(CONFLICT, NOT_REJECTED)
    except UndoAfterStartError:
        return _error(CONFLICT, UNDO_AFTER_START)


@router.post(
    "/{sequence_id}/undo-approval",
    response_model=SequenceDetail,
    responses=_ACTION_RESPONSES,
)
def undo_approval(sequence_id: SequenceId, request: Request, approver: Approver, db: Db) -> Any:
    """Take an approval back; refused (409) once the campaign has started sending."""
    try:
        return review.undo_approval(db, approver, sequence_id, ip_address=_client_ip(request))
    except SequenceNotFoundError:
        return _error(NOT_FOUND, SEQUENCE_NOT_FOUND)
    except NotApprovedError:
        return _error(CONFLICT, NOT_APPROVED)
    except UndoAfterStartError:
        return _error(CONFLICT, UNDO_AFTER_START)
