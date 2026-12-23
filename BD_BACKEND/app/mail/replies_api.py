"""Reply routes under /replies: list, detail, mark handled, relabel and simulate (M6-A7).

Needed so reps (own replies) and admins (read-only) can work the replies the
pipeline stored, and so the admin can inject a fake reply under the mock sender. Thin handlers:
the rules, scoping and audit are in replies.py. Permissions: VIEW_REPLIES to read, HANDLE_REPLY
to mark handled or relabel (then campaign owner or lead owner, object-level), SIMULATE_REPLY to
simulate. Errors use fixed messages: 404 unknown or not allowed, 409 wrong state (including
already handled), 422 bad label or choice.
"""

import logging
import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.mail import replies
from app.mail.models import ReplyCategory
from app.mail.replies import (
    InvalidHandlingError,
    InvalidManualLabelError,
    NoAiResultError,
    ReplyAlreadyHandledError,
    ReplyFilters,
    ReplyNotFoundError,
    ReplyNotRelabelableError,
    SimulationNotSentError,
    SimulationNotStoredError,
)
from app.mail.reply_schemas import (
    HandleRequest,
    LabelRequest,
    ReplyDetail,
    ReplyListResponse,
    ReplyProblemResponse,
    SimulateAccepted,
    SimulateRequest,
)
from app.mail.simulate import SimulationNotAllowedError, SimulationTargetNotFoundError
from app.mail.tasks import queue_notify, queue_triage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/replies", tags=["replies"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
ACCEPTED = 202
NOT_FOUND = 404
CONFLICT = 409
UNPROCESSABLE = 422
MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_REPLIES))]
Handler = Annotated[User, Depends(require_permission(Permission.HANDLE_REPLY))]
Simulator = Annotated[User, Depends(require_permission(Permission.SIMULATE_REPLY))]
ReplyId = Annotated[uuid.UUID, Path()]


def get_triage_queue() -> Callable[[uuid.UUID], bool]:
    """FastAPI dependency: the function that queues a triage job (tests override it)."""
    return queue_triage


TriageQueue = Annotated[Callable[[uuid.UUID], bool], Depends(get_triage_queue)]


def get_notify_queue() -> Callable[[uuid.UUID], bool]:
    """FastAPI dependency: the function that queues a reply alert job (tests override it)."""
    return queue_notify


NotifyQueue = Annotated[Callable[[uuid.UUID], bool], Depends(get_notify_queue)]

_NOT_FOUND_RESPONSE = {
    "model": ReplyProblemResponse,
    "description": "No such reply, or the caller may not see or act on it.",
}


def _problem(status: int, code: str, detail: str) -> JSONResponse:
    """A fixed-message error body; never echoes input."""
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def _reply_not_found() -> JSONResponse:
    """The 404 answer shared by every reply route."""
    return _problem(NOT_FOUND, "reply_not_found", "Reply not found")


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


@router.get("", response_model=ReplyListResponse)
def list_replies(
    viewer: Viewer,
    db: Db,
    campaign_id: Annotated[uuid.UUID | None, Query()] = None,
    category: Annotated[ReplyCategory | None, Query()] = None,
    handled: Annotated[bool | None, Query()] = None,
    needs_attention: Annotated[
        bool | None, Query(description="True: unclear or unclassified replies only.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    """Classified replies, newest first: a rep sees own, admins see all."""
    filters = ReplyFilters(
        campaign_id=campaign_id,
        category=category,
        handled=handled,
        needs_attention=needs_attention,
    )
    return replies.list_replies(db, viewer, filters, limit=limit, offset=offset)


@router.post(
    "/simulate",
    status_code=ACCEPTED,
    response_model=SimulateAccepted,
    responses={
        NOT_FOUND: {"model": ReplyProblemResponse, "description": "No such Outbox message."},
        CONFLICT: {
            "model": ReplyProblemResponse,
            "description": "Not sent yet, or the mock sender is not active.",
        },
    },
)
def simulate_reply(
    body: SimulateRequest, simulator: Simulator, db: Db, request: Request, queue: TriageQueue
) -> Any:
    """Admin only, mock sender only: store a fake reply and queue its triage like a polled one."""
    try:
        reply_id = replies.simulate(
            db,
            simulator,
            body.message_id,
            body.body,
            body.subject,
            ip_address=_client_ip(request),
        )
    except SimulationTargetNotFoundError:
        return _problem(NOT_FOUND, "message_not_found", "Message not found")
    except SimulationNotSentError:
        return _problem(CONFLICT, "not_sent", "This email has not been sent yet")
    except SimulationNotAllowedError:
        return _problem(
            CONFLICT,
            "simulation_not_allowed",
            "Replies can only be simulated while the mock sender is active",
        )
    except SimulationNotStoredError:
        return _problem(CONFLICT, "simulation_failed", "The reply could not be stored")
    db.commit()
    # After the commit, so the job always finds the stored reply.
    return SimulateAccepted(reply_id=reply_id, triage_queued=queue(reply_id))


@router.get("/{reply_id}", response_model=ReplyDetail, responses={NOT_FOUND: _NOT_FOUND_RESPONSE})
def get_reply(reply_id: ReplyId, viewer: Viewer, db: Db) -> Any:
    """One reply with the whole conversation as plain text (show it escaped, never as HTML)."""
    try:
        return replies.get_reply_detail(db, viewer, reply_id)
    except ReplyNotFoundError:
        return _reply_not_found()


def _already_handled() -> JSONResponse:
    """The 409 answer for a reply somebody else handled first."""
    return _problem(CONFLICT, "already_handled", "This reply is already handled")


@router.post(
    "/{reply_id}/handled",
    response_model=ReplyDetail,
    responses={
        NOT_FOUND: _NOT_FOUND_RESPONSE,
        CONFLICT: {
            "model": ReplyProblemResponse,
            "description": "Already handled, or there is no AI result to accept.",
        },
        UNPROCESSABLE: {
            "model": ReplyProblemResponse,
            "description": "The chosen result or note is not allowed.",
        },
    },
)
def mark_reply_handled(
    reply_id: ReplyId,
    body: HandleRequest,
    handler: Handler,
    db: Db,
    request: Request,
    notify: NotifyQueue,
) -> Any:
    """The campaign owner or lead owner marks the reply handled; its SLA reminders stop."""
    try:
        outcome = replies.mark_handled(
            db,
            handler,
            reply_id,
            via=body.via,
            category=body.category,
            note=body.note,
            ip_address=_client_ip(request),
        )
    except ReplyNotFoundError:
        return _reply_not_found()
    except ReplyAlreadyHandledError:
        return _already_handled()
    except NoAiResultError:
        return _problem(CONFLICT, "no_ai_result", "There is no AI result to accept")
    except InvalidHandlingError as error:
        # The message is one of the service's fixed sentences, never the input.
        return _problem(UNPROCESSABLE, "invalid_handling", str(error))
    db.commit()
    if outcome.send_alert:
        # After the commit, so the job sees the new result. The handling is already saved, so a
        # queue failure is logged, not reported as a failed request.
        try:
            notify(reply_id)
        except Exception:  # noqa: BLE001 - any queue failure; the handling is committed
            logger.exception("could not queue the reply alert for reply %s", reply_id)
    return outcome.detail


@router.post(
    "/{reply_id}/label",
    response_model=ReplyDetail,
    responses={
        NOT_FOUND: _NOT_FOUND_RESPONSE,
        CONFLICT: {
            "model": ReplyProblemResponse,
            "description": "Not unclear or unclassified, or already handled.",
        },
        UNPROCESSABLE: {
            "model": ReplyProblemResponse,
            "description": "Unclear, unclassified and other are not labels a rep can pick.",
        },
    },
)
def label_reply(
    reply_id: ReplyId, body: LabelRequest, handler: Handler, db: Db, request: Request
) -> Any:
    """Label an unclear or unclassified reply; the stop and opt-out effects re-run safely."""
    try:
        detail = replies.relabel(
            db, handler, reply_id, body.category, ip_address=_client_ip(request)
        )
    except ReplyNotFoundError:
        return _reply_not_found()
    except ReplyAlreadyHandledError:
        return _already_handled()
    except ReplyNotRelabelableError:
        return _problem(
            CONFLICT, "not_relabelable", "Only an unclear or unclassified reply can be relabeled"
        )
    except InvalidManualLabelError:
        return _problem(UNPROCESSABLE, "invalid_label", "Pick one of the six real categories")
    db.commit()
    return detail
