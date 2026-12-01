"""Campaign operation routes under /campaigns: start, pause, resume and the estimate (M5-A4).

Needed so the owning rep can start, pause and resume a campaign and see when it can finish
(D-015, D-083), and a manager or admin can read the estimate. Lives in outreach because campaigns
may not import outreach. Thin handlers: the rules are in campaign_control.py. Start, pause and
resume need OPERATE_CAMPAIGN (rep only) and the estimate needs VIEW_OUTBOX; each service re-checks
ownership. Errors use fixed messages and never echo input: 404 unknown campaign (or another rep's),
409 wrong state, no mailbox, ambiguous mailbox, or nothing to plan.
"""

import functools
import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns.services import CampaignNotFoundError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.outreach import campaign_control
from app.outreach.campaign_control import CampaignStateError, NoPlannableLeadsError
from app.outreach.planning import AmbiguousMailboxError, NoMailboxError
from app.outreach.schemas import (
    ControlProblemResponse,
    EstimateResponse,
    PauseResponse,
    ResumeResponse,
    StartResponse,
)

router = APIRouter(prefix="/campaigns", tags=["campaign-control"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
CONFLICT = 409
NOT_FOUND = 404

Db = Annotated[Session, Depends(get_session)]
Operator = Annotated[User, Depends(require_permission(Permission.OPERATE_CAMPAIGN))]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_OUTBOX))]
CampaignId = Annotated[uuid.UUID, Path()]

RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Not the campaign's owner (a manager or admin is read-only)."},
    NOT_FOUND: {
        "model": ControlProblemResponse,
        "description": "No such campaign, or another rep's.",
    },
    CONFLICT: {"model": ControlProblemResponse, "description": "Wrong state, or nothing to plan."},
}


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _problem(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    """A fixed-message error body; `extra` carries counts, never input."""
    return JSONResponse(status_code=status, content={"detail": detail, "code": code, **extra})


def _map_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn the services' errors into fixed-message 404 and 409 answers."""

    @functools.wraps(handler)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return handler(*args, **kwargs)
        except CampaignNotFoundError:
            return _problem(NOT_FOUND, "campaign_not_found", "Campaign not found")
        except CampaignStateError:
            return _problem(
                CONFLICT, "campaign_state", "The campaign is not in a state that allows this"
            )
        except NoMailboxError:
            return _problem(
                CONFLICT, "no_mailbox", "The campaign has no active mailbox to send from"
            )
        except AmbiguousMailboxError:
            return _problem(
                CONFLICT, "ambiguous_mailbox", "More than one mailbox could send this campaign"
            )
        except NoPlannableLeadsError as error:
            return _problem(
                CONFLICT, "no_plannable_leads", "No lead can be sent to", skipped=error.skipped
            )

    return wrapper


@router.post("/{campaign_id}/start", response_model=StartResponse, responses=RESPONSES)
@_map_errors
def start_campaign(campaign_id: CampaignId, request: Request, operator: Operator, db: Db) -> Any:
    """Start sending an approved campaign (owner only): plans its messages and sets it running."""
    result = campaign_control.start_campaign(
        db, operator, campaign_id, ip_address=_client_ip(request)
    )
    return StartResponse(
        status=result.status.value,
        planned_leads=result.planned_leads,
        created_messages=result.created_messages,
        skipped=result.skipped,
    )


@router.post("/{campaign_id}/pause", response_model=PauseResponse, responses=RESPONSES)
@_map_errors
def pause_campaign(campaign_id: CampaignId, request: Request, operator: Operator, db: Db) -> Any:
    """Pause a running campaign (owner only): waiting messages are held until an explicit resume."""
    result = campaign_control.pause_campaign(
        db, operator, campaign_id, ip_address=_client_ip(request)
    )
    return PauseResponse(status=result.status.value, held_messages=result.held_messages)


@router.post("/{campaign_id}/resume", response_model=ResumeResponse, responses=RESPONSES)
@_map_errors
def resume_campaign(campaign_id: CampaignId, request: Request, operator: Operator, db: Db) -> Any:
    """Resume a paused campaign (owner only); held messages are planned again from now (D-015)."""
    result = campaign_control.resume_campaign(
        db, operator, campaign_id, ip_address=_client_ip(request)
    )
    return ResumeResponse(status=result.status.value, resumed_messages=result.resumed_messages)


@router.get("/{campaign_id}/estimate", response_model=EstimateResponse, responses=RESPONSES)
@_map_errors
def get_estimate(campaign_id: CampaignId, viewer: Viewer, db: Db) -> Any:
    """When the campaign can finish under the limits (an approximation; read-only for managers)."""
    estimate = campaign_control.estimate_campaign(db, viewer, campaign_id)
    return EstimateResponse(
        status=estimate.status.value,
        remaining_first_emails=estimate.remaining_first_emails,
        daily_capacity=estimate.daily_capacity,
        first_email_business_days=estimate.first_email_business_days,
        estimated_first_email_end=estimate.estimated_first_email_end,
        estimated_end_date=estimate.estimated_end_date,
        target_completion_date=estimate.target_completion_date,
        target_met=estimate.target_met,
        sequence_calendar_days=estimate.sequence_calendar_days,
        warnings=estimate.warnings,
        assumptions=estimate.assumptions,
    )
