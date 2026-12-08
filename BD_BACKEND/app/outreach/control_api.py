"""Campaign operation routes under /campaigns: start, pause, resume, estimate, status, results.

Needed so the owning rep can start, pause and resume a campaign and see when it can finish
(D-015, D-083), and a manager or admin can read the estimate. M5-A8 adds the per-lead
sending-status read and the results CSV download (D-087). Lives in outreach because campaigns
may not import outreach. Thin handlers: the rules are in campaign_control.py, progress.py and
results.py. Start, pause and resume need OPERATE_CAMPAIGN (rep only), the estimate and the status
need VIEW_OUTBOX and the CSV needs EXPORT_CSV; each service re-checks ownership. Errors use fixed
messages and never echo input: 404 unknown campaign (or another rep's), 409 wrong state, no
mailbox, ambiguous mailbox, or nothing to plan, 422 a results file that is too large.
"""

import functools
import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns import review
from app.campaigns.review import (
    ApprovalNotRequestableError,
    SequenceNotFoundError,
    SignOffNotPossibleError,
)
from app.campaigns.review_schemas import SequenceDetail
from app.campaigns.services import CampaignNotFoundError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.notifications.services import notify_approval_requested
from app.outreach import campaign_control, progress, results
from app.outreach.campaign_control import (
    CampaignStateError,
    DraftsNotApprovedError,
    NoPlannableLeadsError,
)
from app.outreach.planning import AmbiguousMailboxError, NoMailboxError
from app.outreach.schemas import (
    CampaignEstimateResponse,
    ControlProblemResponse,
    PauseResponse,
    ResumeResponse,
    SendingStatusResponse,
    StartResponse,
)

router = APIRouter(prefix="/campaigns", tags=["campaign-control"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
CONFLICT = 409
NOT_FOUND = 404
UNPROCESSABLE = 422
CSV_MEDIA_TYPE = "text/csv; charset=utf-8"
MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50

Db = Annotated[Session, Depends(get_session)]
Requester = Annotated[User, Depends(require_permission(Permission.REQUEST_CAMPAIGN_APPROVAL))]
Operator = Annotated[User, Depends(require_permission(Permission.OPERATE_CAMPAIGN))]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_OUTBOX))]
Exporter = Annotated[User, Depends(require_permission(Permission.EXPORT_CSV))]
CampaignId = Annotated[uuid.UUID, Path()]
SequenceId = Annotated[uuid.UUID, Path()]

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
        except SequenceNotFoundError:
            return _problem(NOT_FOUND, "sequence_not_found", "Sequence not found")
        except SignOffNotPossibleError:
            return _problem(
                CONFLICT, "not_in_approval_flow", "The campaign is not waiting for approval"
            )
        except ApprovalNotRequestableError:
            return _problem(
                CONFLICT,
                "approval_not_requestable",
                "This lead's emails must be Ready (not generating, needing attention or already "
                "approved) before approval can be requested",
            )
        except CampaignStateError:
            return _problem(
                CONFLICT, "campaign_state", "The campaign is not in a state that allows this"
            )
        except DraftsNotApprovedError:
            return _problem(
                CONFLICT,
                "drafts_not_approved",
                "An admin must approve the drafts and attachments first",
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


@router.post(
    "/sequences/{sequence_id}/request-approval",
    response_model=SequenceDetail,
    responses=RESPONSES,
)
@_map_errors
def request_approval(
    sequence_id: SequenceId, request: Request, requester: Requester, db: Db
) -> Any:
    """The owning rep asks the admin to approve one lead; the admins get a bell alert (T-224).

    Only that lead's status changes. Lives here because the alert comes from `notifications`,
    which `campaigns` may not import. The request and the alert are saved in one transaction.
    """
    campaign = review.request_approval(
        db, requester, sequence_id, ip_address=_client_ip(request), commit=False
    )
    notify_approval_requested(db, campaign)
    db.commit()
    return review.get_sequence(db, requester, sequence_id)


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


@router.get("/{campaign_id}/estimate", response_model=CampaignEstimateResponse, responses=RESPONSES)
@_map_errors
def get_estimate(campaign_id: CampaignId, viewer: Viewer, db: Db) -> Any:
    """When the campaign can finish under the limits (an approximation; read-only for managers)."""
    estimate = campaign_control.estimate_campaign(db, viewer, campaign_id)
    return CampaignEstimateResponse(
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


@router.get(
    "/{campaign_id}/sending-status", response_model=SendingStatusResponse, responses=RESPONSES
)
@_map_errors
def get_sending_status(
    campaign_id: CampaignId,
    viewer: Viewer,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    """Per-lead status of the three emails and the campaign totals (read-only for managers)."""
    return progress.get_sending_status(db, viewer, campaign_id, limit=limit, offset=offset)


@router.get(
    "/{campaign_id}/results.csv",
    response_class=Response,
    responses={
        200: {"content": {"text/csv": {}}, "description": "One row per recipient."},
        NOT_FOUND: RESPONSES[NOT_FOUND],
        UNPROCESSABLE: {"description": "More recipients than one export holds."},
    },
)
@_map_errors
def download_results(campaign_id: CampaignId, request: Request, exporter: Exporter, db: Db) -> Any:
    """Download the campaign results as CSV (audited, D-087)."""
    try:
        export = results.export_results(db, exporter, campaign_id, ip_address=_client_ip(request))
    except results.ResultsTooLargeError as error:
        return _problem(
            UNPROCESSABLE,
            "results_too_large",
            f"{error.total} recipients; one export holds at most {error.limit}",
        )
    filename = f"campaign-results-{campaign_id}.csv"
    return Response(
        content=export.csv,
        media_type=CSV_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
