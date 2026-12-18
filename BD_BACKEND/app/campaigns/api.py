"""Campaign routes under /campaigns: create, submit, retry, list, detail and leads (M4-B1, B3).

Needed so the wizard can create a campaign from a segment or a search and the owner (and, read-only,
managers and admins) can follow it. Thin handlers: every rule lives in campaigns.services.
Creating, submitting and retrying need CREATE_CAMPAIGN (reps), reading needs VIEW_CAMPAIGNS
(all roles); ownership is checked again in the service. Errors use fixed messages and never
echo input.
Owned by workstream W2.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns import services
from app.campaigns.attachments_api import router as attachments_router
from app.campaigns.schemas import (
    CampaignCreate,
    CampaignLeadListResponse,
    CampaignLeadsAdd,
    CampaignLeadsAddResponse,
    CampaignListResponse,
    CampaignResponse,
)
from app.campaigns.selection import (
    InvalidSegmentFiltersError,
    NoSelectedLeadsFoundError,
    TooManyLeadsError,
)
from app.campaigns.services import (
    CampaignNameConflictError,
    CampaignFullyApprovedError,
    CampaignNotDraftError,
    CampaignNotFoundError,
    CampaignNotGeneratingError,
    InvalidTargetDateError,
    NoEligibleLeadsError,
    SequenceQueue,
)
from app.campaigns.setting_override import InvalidCustomSettingsError
from app.campaigns.tasks import queue_draft_sequences
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.leads.segments import SegmentNotFoundError

router = APIRouter(prefix="/campaigns", tags=["campaigns"])
router.include_router(attachments_router)

UNPROCESSABLE = 422  # a number, as in leads/search_api.py: the named constant is deprecated
CAMPAIGN_NOT_FOUND = "Campaign not found"
SEGMENT_NOT_FOUND = "Segment not found"
SEGMENT_FILTERS_INVALID = "The segment's saved filters are no longer valid"
TOO_MANY_LEADS = "Too many leads for one campaign; narrow the selection"
NO_SELECTED_LEADS = "None of the selected leads were found"
INVALID_TARGET_DATE = "The target date cannot be in the past"
INVALID_CUSTOM_SETTINGS = "The custom sending settings are not valid"
NOT_A_DRAFT = "The campaign was already submitted"
LEADS_NOT_ADDABLE = "Contacts cannot be added to the campaign in its current stage."
LEADS_FULLY_APPROVED = "All leads are already approved, so contacts can no longer be added."
NO_ELIGIBLE_LEADS = "The campaign has no eligible leads"
NOT_GENERATING = "The campaign is not generating, so there is nothing to retry"
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

Db = Annotated[Session, Depends(get_session)]
Author = Annotated[User, Depends(require_permission(Permission.CREATE_CAMPAIGN))]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_CAMPAIGNS))]


def get_sequence_queue() -> SequenceQueue:
    """FastAPI dependency: the function that queues the draft jobs (tests override it)."""
    return queue_draft_sequences


Queue = Annotated[SequenceQueue, Depends(get_sequence_queue)]


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _error(status_code: int, detail: str) -> JSONResponse:
    """A fixed-message error body."""
    return JSONResponse(status_code=status_code, content={"detail": detail})


@router.post(
    "",
    response_model=CampaignResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"description": "No such segment, or someone else's private one."},
        422: {"description": "Invalid request, stale filters, past date or too many leads."},
    },
)
def create_campaign(body: CampaignCreate, request: Request, author: Author, db: Db) -> Any:
    """Create a draft campaign owned by the caller, with every selected lead's eligibility."""
    try:
        return services.create_campaign(db, author, body, ip_address=_client_ip(request))
    except CampaignNameConflictError as error:
        return _error(status.HTTP_409_CONFLICT, str(error))
    except SegmentNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, SEGMENT_NOT_FOUND)
    except InvalidSegmentFiltersError:
        return _error(UNPROCESSABLE, SEGMENT_FILTERS_INVALID)
    except InvalidTargetDateError:
        return _error(UNPROCESSABLE, INVALID_TARGET_DATE)
    except TooManyLeadsError:
        return _error(UNPROCESSABLE, TOO_MANY_LEADS)
    except NoSelectedLeadsFoundError:
        return _error(UNPROCESSABLE, NO_SELECTED_LEADS)
    except InvalidCustomSettingsError as error:
        # Fixed rule texts that never echo the submitted values.
        return JSONResponse(
            status_code=UNPROCESSABLE,
            content={
                "detail": INVALID_CUSTOM_SETTINGS,
                "problems": error.problems,
                "field_errors": error.field_errors,
            },
        )


@router.post(
    "/{campaign_id}/submit",
    response_model=CampaignResponse,
    responses={
        403: {"description": "Not the campaign's owner (a manager or admin is read-only)."},
        404: {"description": "No such campaign, or another rep's."},
        409: {"description": "The campaign was already submitted."},
        422: {"description": "The campaign has no eligible leads."},
    },
)
def submit_campaign(campaign_id: uuid.UUID, author: Author, db: Db, queue: Queue) -> Any:
    """Submit the caller's draft campaign: it moves to generating and its drafts are queued."""
    try:
        return services.submit_campaign(db, author, campaign_id, queue=queue)
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
    except CampaignNotDraftError:
        return _error(status.HTTP_409_CONFLICT, NOT_A_DRAFT)
    except NoEligibleLeadsError:
        return _error(UNPROCESSABLE, NO_ELIGIBLE_LEADS)


@router.post(
    "/{campaign_id}/leads",
    response_model=CampaignLeadsAddResponse,
    responses={
        403: {"description": "Not the campaign's owner (a manager or admin is read-only)."},
        404: {"description": "No such campaign, or another rep's."},
        409: {
            "description": (
                "Adding is not possible in the campaign's stage (generating, running, paused, "
                "pending admin approval, completed or cancelled), or every lead is already "
                "approved or sending is scheduled."
            )
        },
        422: {"description": "No ids, more than 500, or a repeated id."},
    },
)
def add_campaign_leads(
    campaign_id: uuid.UUID,
    body: CampaignLeadsAdd,
    request: Request,
    author: Author,
    db: Db,
    queue: Queue,
) -> Any:
    """Add leads to the caller's campaign; ineligible ones are skipped with a reason.

    Allowed while the campaign is a draft, in review, waiting for approval or approved. Past
    drafting, only the new leads are drafted (the campaign shows "generating" until they are
    done) and nobody else's drafts or approvals change. Refused once every lead is approved.
    """
    try:
        return services.add_leads(
            db, author, campaign_id, body.person_ids, queue=queue, ip_address=_client_ip(request)
        )
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
    except CampaignNotDraftError:
        return _error(status.HTTP_409_CONFLICT, LEADS_NOT_ADDABLE)
    except CampaignFullyApprovedError:
        return _error(status.HTTP_409_CONFLICT, LEADS_FULLY_APPROVED)


@router.post(
    "/{campaign_id}/retry",
    response_model=CampaignResponse,
    responses={
        403: {"description": "Not the campaign's owner (a manager or admin is read-only)."},
        404: {"description": "No such campaign, or another rep's."},
        409: {"description": "The campaign is not generating."},
    },
)
def retry_campaign(campaign_id: uuid.UUID, author: Author, db: Db, queue: Queue) -> Any:
    """Queue the draft job again for every sequence still generating (after an outage)."""
    try:
        return services.retry_campaign(db, author, campaign_id, queue=queue)
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
    except CampaignNotGeneratingError:
        return _error(status.HTTP_409_CONFLICT, NOT_GENERATING)


@router.get("", response_model=CampaignListResponse)
def list_campaigns(viewer: Viewer, db: Db) -> CampaignListResponse:
    """List the campaigns the caller may see: a rep's own, or all of them for a manager or admin."""
    return services.list_campaigns(db, viewer)


@router.get(
    "/{campaign_id}",
    response_model=CampaignResponse,
    responses={404: {"description": "No such campaign, or another rep's."}},
)
def get_campaign(campaign_id: uuid.UUID, viewer: Viewer, db: Db) -> Any:
    """Return one campaign with its lead counts."""
    try:
        return services.get_campaign(db, viewer, campaign_id)
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)


@router.get(
    "/{campaign_id}/leads",
    response_model=CampaignLeadListResponse,
    responses={404: {"description": "No such campaign, or another rep's."}},
)
def list_campaign_leads(
    campaign_id: uuid.UUID,
    viewer: Viewer,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    """One page of the campaign's leads with their eligibility and drafting progress."""
    try:
        return services.list_campaign_leads(db, viewer, campaign_id, limit=limit, offset=offset)
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
