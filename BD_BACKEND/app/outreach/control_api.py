"""Campaign operation routes under /campaigns: mailbox, start, pause, resume, estimate, results.

PUT /campaigns/{id}/mailbox lets the owning rep choose which of their own mailboxes sends the
campaign before it starts (a rep may hold several mailboxes).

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
from app.campaigns.models import ValidatorCheck
from app.campaigns.review import (
    ApprovalNotRequestableError,
    ApprovalNotRequestedError,
    CheckNotIgnorableError,
    SectionNotEditableError,
    SequenceNotFoundError,
    SignOffNotPossibleError,
)
from app.campaigns.review_schemas import (
    EmailAiAssistRequest,
    EmailAiAssistResponse,
    IgnoreCheckRequest,
    SequenceDetail,
)
from app.campaigns.schemas import ApprovalBatchResponse
from app.campaigns.services import CampaignNotFoundError, get_campaign
from app.campaigns.wiring import (
    AiInvalidOutputError,
    AiUnavailableError,
    DraftingEngine,
    get_drafting_engine,
)
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.notifications.services import notify_approval_requested
from app.outreach import campaign_changes, campaign_control, mailboxes, monitor, progress, results
from app.outreach.campaign_changes import (
    LeadAlreadyContactedError,
    MessageNotEditableError,
    MessageNotFoundError,
)
from app.outreach.campaign_control import (
    ApprovalPendingError,
    CampaignStateError,
    DraftsNotApprovedError,
    NoPlannableLeadsError,
)
from app.outreach.monitor import QueueFilter
from app.outreach.monitor_schemas import (
    ActivityResponse,
    ApproveChangesResponse,
    EditMessageRequest,
    EditMessageResponse,
    EditSectionsRequest,
    InspectResponse,
    MessageDetail,
    MonitorResponse,
    QueueResponse,
    RemoveLeadResponse,
)
from app.outreach.planning import AmbiguousMailboxError, NoMailboxError
from app.outreach.schemas import (
    CampaignEstimateResponse,
    CampaignMailboxResponse,
    CampaignMailboxUpdate,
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
BAD_GATEWAY = 502
SERVICE_UNAVAILABLE = 503
CSV_MEDIA_TYPE = "text/csv; charset=utf-8"
MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50


def get_monitor_engine() -> DraftingEngine:
    """FastAPI dependency: the drafting engine behind the inspect editor (tests override it)."""
    return get_drafting_engine()


Db = Annotated[Session, Depends(get_session)]
Requester = Annotated[User, Depends(require_permission(Permission.REQUEST_CAMPAIGN_APPROVAL))]
Engine = Annotated[DraftingEngine, Depends(get_monitor_engine)]
Operator = Annotated[User, Depends(require_permission(Permission.OPERATE_CAMPAIGN))]
# Pause, resume and edit of a run: the owner rep or any admin (object-level check in the service).
RunController = Annotated[User, Depends(require_permission(Permission.CONTROL_CAMPAIGN_RUN))]
# Choosing a campaign's sender is part of authoring it, so it needs the creation permission.
CampaignAuthor = Annotated[User, Depends(require_permission(Permission.CREATE_CAMPAIGN))]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_OUTBOX))]
Approver = Annotated[User, Depends(require_permission(Permission.APPROVE_CAMPAIGN_CHANGES))]
# Approving every waiting lead is the per-lead approval (APPROVE_DRAFT) applied to the campaign.
DraftApprover = Annotated[User, Depends(require_permission(Permission.APPROVE_DRAFT))]
MessageId = Annotated[uuid.UUID, Path()]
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
        except ApprovalNotRequestedError:
            return _problem(
                CONFLICT, "no_open_request", "No lead of this campaign is waiting for approval"
            )
        except MessageNotFoundError:
            return _problem(NOT_FOUND, "message_not_found", "Email not found")
        except LeadAlreadyContactedError:
            return _problem(
                CONFLICT,
                "lead_already_contacted",
                "An email to this lead was already sent, so it cannot be removed",
            )
        except MessageNotEditableError:
            return _problem(
                CONFLICT, "message_not_editable", "Only an unsent, held email can be edited"
            )
        except SectionNotEditableError:
            return _problem(
                UNPROCESSABLE,
                "section_not_editable",
                "Only the AI-written sections of this email can be edited",
            )
        except CheckNotIgnorableError:
            return _problem(UNPROCESSABLE, "check_not_ignorable", "This check cannot be ignored")
        except AiUnavailableError:
            return _problem(
                SERVICE_UNAVAILABLE,
                "ai_unavailable",
                "AI assistant is unavailable right now. You can still edit manually.",
            )
        except AiInvalidOutputError:
            return _problem(
                BAD_GATEWAY, "ai_unusable", "The AI answer could not be used. Please try again."
            )
        except ApprovalPendingError:
            return _problem(
                CONFLICT, "approval_pending", "An admin must approve the changes before resuming"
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
        except mailboxes.MailboxNotUsableError:
            return _problem(
                UNPROCESSABLE,
                "mailbox_not_usable",
                "Choose one of your own active mailboxes",
            )
        except mailboxes.CampaignMailboxLockedError:
            return _problem(
                CONFLICT,
                "mailbox_locked",
                "The mailbox cannot change once the campaign has started",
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


@router.post(
    "/{campaign_id}/request-approval",
    response_model=ApprovalBatchResponse,
    responses=RESPONSES,
)
@_map_errors
def request_campaign_approval(
    campaign_id: CampaignId, request: Request, requester: Requester, db: Db
) -> Any:
    """The owning rep asks the admin to approve every eligible lead at once (T-235).

    Same permission, eligibility rule and audit events as the per-lead request, one per lead, with
    scope 'campaign'. The leads, the campaign status and the admin alert are saved in one
    transaction.
    """
    batch = review.request_approval_all(
        db, requester, campaign_id, ip_address=_client_ip(request), commit=False
    )
    notify_approval_requested(db, batch.campaign)
    db.commit()
    return ApprovalBatchResponse(
        campaign=get_campaign(db, requester, campaign_id),
        changed_count=batch.changed,
        skipped_count=batch.skipped,
    )


@router.post(
    "/{campaign_id}/approve-all",
    response_model=ApprovalBatchResponse,
    responses=RESPONSES,
)
@_map_errors
def approve_all_leads(
    campaign_id: CampaignId, request: Request, approver: DraftApprover, db: Db, engine: Engine
) -> Any:
    """Admin approval of every lead of the campaign that is waiting for approval (T-235).

    Same permission, final check and audit event as the per-lead approve, one per lead, in one
    transaction; the campaign becomes Approved when no lead is left waiting.
    """
    batch = review.approve_all(db, approver, campaign_id, engine, ip_address=_client_ip(request))
    return ApprovalBatchResponse(
        campaign=get_campaign(db, approver, campaign_id),
        changed_count=batch.changed,
        skipped_count=batch.skipped,
    )


@router.put("/{campaign_id}/mailbox", response_model=CampaignMailboxResponse, responses=RESPONSES)
@_map_errors
def assign_campaign_mailbox(
    campaign_id: CampaignId,
    body: CampaignMailboxUpdate,
    request: Request,
    author: CampaignAuthor,
    db: Db,
) -> Any:
    """Choose which of the rep's own mailboxes sends this campaign (owner only, before start)."""
    campaign = mailboxes.assign_campaign_mailbox(
        db, author, campaign_id, body.mailbox_id, ip_address=_client_ip(request)
    )
    return CampaignMailboxResponse(campaign_id=campaign.id, mailbox_id=body.mailbox_id)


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
def pause_campaign(
    campaign_id: CampaignId, request: Request, operator: RunController, db: Db
) -> Any:
    """Pause a running campaign (owner or admin): waiting messages are held until resumed."""
    result = campaign_control.pause_campaign(
        db, operator, campaign_id, ip_address=_client_ip(request)
    )
    return PauseResponse(status=result.status.value, held_messages=result.held_messages)


@router.post("/{campaign_id}/resume", response_model=ResumeResponse, responses=RESPONSES)
@_map_errors
def resume_campaign(
    campaign_id: CampaignId, request: Request, operator: RunController, db: Db
) -> Any:
    """Resume a paused campaign (owner or admin); held messages are re-planned (D-015)."""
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


@router.get("/{campaign_id}/monitor", response_model=MonitorResponse, responses=RESPONSES)
@_map_errors
def get_monitor(campaign_id: CampaignId, viewer: Viewer, db: Db) -> Any:
    """Execution monitor header: status, counters, next send time and the allowed buttons."""
    return monitor.get_monitor(db, viewer, campaign_id)


@router.get("/{campaign_id}/queue", response_model=QueueResponse, responses=RESPONSES)
@_map_errors
def get_queue(
    campaign_id: CampaignId,
    viewer: Viewer,
    db: Db,
    status: Annotated[QueueFilter, Query()] = QueueFilter.ALL,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    """The job queue: one row per email, filterable by tab (all, sent, queued, paused, failed)."""
    return monitor.list_queue(
        db, viewer, campaign_id, queue_filter=status, limit=limit, offset=offset
    )


@router.get("/{campaign_id}/activity", response_model=ActivityResponse, responses=RESPONSES)
@_map_errors
def get_activity(campaign_id: CampaignId, viewer: Viewer, db: Db) -> Any:
    """Start, pause, edit, approval and resume events of the campaign, newest first."""
    return monitor.get_activity(db, viewer, campaign_id)


@router.get(
    "/{campaign_id}/messages/{message_id}", response_model=MessageDetail, responses=RESPONSES
)
@_map_errors
def get_message(campaign_id: CampaignId, message_id: MessageId, viewer: Viewer, db: Db) -> Any:
    """Subject and body of one queued email (inspect)."""
    return monitor.get_message(db, viewer, campaign_id, message_id)


@router.patch(
    "/{campaign_id}/messages/{message_id}",
    response_model=EditMessageResponse,
    responses=RESPONSES,
)
@_map_errors
def edit_message(
    campaign_id: CampaignId,
    message_id: MessageId,
    body: EditMessageRequest,
    request: Request,
    operator: RunController,
    db: Db,
) -> Any:
    """Edit a held email of a paused campaign (owner or admin); the campaign then needs approval."""
    result = campaign_changes.edit_unsent_message(
        db,
        operator,
        campaign_id,
        message_id,
        subject=body.subject,
        body=body.body,
        ip_address=_client_ip(request),
    )
    return EditMessageResponse(status=result.status.value, changed_fields=result.changed_fields)


@router.get(
    "/{campaign_id}/messages/{message_id}/inspect",
    response_model=InspectResponse,
    responses=RESPONSES,
)
@_map_errors
def inspect_message(campaign_id: CampaignId, message_id: MessageId, viewer: Viewer, db: Db) -> Any:
    """The lead's whole sequence (three steps) with each step's queue state, for the editor."""
    return monitor.get_inspect(db, viewer, campaign_id, message_id)


@router.patch(
    "/{campaign_id}/messages/{message_id}/sections",
    response_model=InspectResponse,
    responses={**RESPONSES, UNPROCESSABLE: {"description": "A fixed or unknown section."}},
)
@_map_errors
def edit_message_sections(
    campaign_id: CampaignId,
    message_id: MessageId,
    body: EditSectionsRequest,
    request: Request,
    operator: RunController,
    db: Db,
    engine: Engine,
) -> Any:
    """Edit AI sections of a held email (owner only); checks re-run and approval is required."""
    campaign_changes.edit_unsent_sections(
        db,
        operator,
        campaign_id,
        message_id,
        body.ai_sections,
        engine,
        ip_address=_client_ip(request),
    )
    return monitor.get_inspect(db, operator, campaign_id, message_id)


@router.put(
    "/{campaign_id}/messages/{message_id}/checks/{check}/ignore",
    response_model=InspectResponse,
    responses={**RESPONSES, UNPROCESSABLE: {"description": "A hard-blocking or passing check."}},
)
@_map_errors
def set_message_check_ignored(
    campaign_id: CampaignId,
    message_id: MessageId,
    check: ValidatorCheck,
    body: IgnoreCheckRequest,
    request: Request,
    operator: RunController,
    db: Db,
) -> Any:
    """Ignore or restore one check of a held email from Inspect (T-352); checks 1 and 9 never."""
    campaign_changes.set_unsent_check_ignored(
        db,
        operator,
        campaign_id,
        message_id,
        check,
        body.ignored,
        ip_address=_client_ip(request),
    )
    return monitor.get_inspect(db, operator, campaign_id, message_id)


@router.post(
    "/{campaign_id}/messages/{message_id}/remove-lead",
    response_model=RemoveLeadResponse,
    responses=RESPONSES,
)
@_map_errors
def remove_lead(
    campaign_id: CampaignId,
    message_id: MessageId,
    request: Request,
    operator: RunController,
    db: Db,
) -> Any:
    """Remove the email's lead and all its unsent emails (owner or admin); 409 once one was sent."""
    result = campaign_changes.remove_lead(
        db, operator, campaign_id, message_id, ip_address=_client_ip(request)
    )
    return RemoveLeadResponse(status=result.status.value, removed_messages=result.removed_messages)


@router.post(
    "/{campaign_id}/messages/{message_id}/ai-assist",
    response_model=EmailAiAssistResponse,
    responses={
        **RESPONSES,
        UNPROCESSABLE: {"description": "A fixed or unknown section."},
        BAD_GATEWAY: {"description": "The AI answered, but not in a usable format."},
        SERVICE_UNAVAILABLE: {"description": "AI is not configured, or did not answer."},
    },
)
@_map_errors
def assist_message(
    campaign_id: CampaignId,
    message_id: MessageId,
    body: EmailAiAssistRequest,
    operator: RunController,
    db: Db,
    engine: Engine,
) -> Any:
    """Suggest AI edits for a held email's sections; nothing is saved until PATCH."""
    return campaign_changes.assist_unsent_message(
        db, operator, campaign_id, message_id, body, engine
    )


@router.post(
    "/{campaign_id}/approve-changes",
    response_model=ApproveChangesResponse,
    responses=RESPONSES,
)
@_map_errors
def approve_changes(campaign_id: CampaignId, request: Request, approver: Approver, db: Db) -> Any:
    """An admin approves the edits of a paused campaign; resume is then allowed."""
    status = campaign_changes.approve_changes(
        db, approver, campaign_id, ip_address=_client_ip(request)
    )
    return ApproveChangesResponse(status=status.value)
