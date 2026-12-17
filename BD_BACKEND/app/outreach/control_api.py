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

import datetime
import functools
import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns import review
from app.campaigns.models import Campaign, SettingOverrideStatus, ValidatorCheck
from app.campaigns.review import (
    ApprovalNotRequestableError,
    ApprovalNotRequestedError,
    CheckNotIgnorableError,
    SectionNotEditableError,
    SequenceNotFoundError,
    SignOffNotPossibleError,
)
from app.campaigns.review_schemas import (
    ApprovalRequestBody,
    EmailAiAssistRequest,
    EmailAiAssistResponse,
    IgnoreCheckRequest,
)
from app.campaigns.schemas import ApprovalBatchResponse
from app.campaigns.services import CampaignNotFoundError, get_campaign
from app.campaigns.setting_rules import bounds_payload
from app.campaigns.wiring import (
    AiInvalidOutputError,
    AiUnavailableError,
    DraftingEngine,
    get_drafting_engine,
)
from app.core.models import User
from app.core.permissions import Permission, is_owner, require_permission
from app.db import get_session
from app.notifications.approval_email import ApprovalKind, queue_approval_email
from app.notifications.services import notify_approval_requested
from app.outreach import (
    campaign_changes,
    campaign_control,
    campaign_settings,
    mailboxes,
    monitor,
    progress,
    results,
    start_slots,
)
from app.outreach.approval_notice_schemas import (
    CampaignApprovalRequestResponse,
    SequenceApprovalRequestResponse,
    SettingOverrideRequestResponse,
    SubmitChangesResponse,
)
from app.outreach.calendar import is_valid_zone_name, load_zone
from app.outreach.campaign_changes import (
    ChangeNotFoundError,
    DraftValidationFailedError,
    LeadAlreadyContactedError,
    MessageNotEditableError,
    MessageNotFoundError,
    NoChangesToSubmitError,
    RepChangesNeedSubmissionError,
)
from app.outreach.campaign_control import (
    ApprovalPendingError,
    ApprovalsIncompleteError,
    CampaignStateError,
    ChangesNotApprovedError,
    DraftsNotApprovedError,
    NoPlannableLeadsError,
)
from app.outreach.campaign_settings import (
    SettingOverrideBlockedError,
    SettingOverrideStateError,
    SettingOverrideView,
)
from app.outreach.mailbox_gate import MailboxNotApprovedError
from app.outreach.models import Mailbox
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
from app.outreach.pause_governance import MissingNoteError
from app.outreach.pause_schemas import (
    AdminFinalizeRequest,
    ApproveChangesRequest,
    PauseChangesResponse,
    PauseRequest,
    PauseReviewResponse,
    RejectChangesRequest,
    RemoveLeadRequest,
    SubmitChangesRequest,
)
from app.outreach.planning import AmbiguousMailboxError, NoMailboxError
from app.outreach.schemas import (
    MAX_TIMEZONE_NAME_LENGTH,
    AvailableSlotsResponse,
    CampaignEstimateResponse,
    CampaignMailboxResponse,
    CampaignMailboxUpdate,
    ControlProblemResponse,
    PauseResponse,
    ResumeResponse,
    SendingDefaultsResponse,
    SendingStatusResponse,
    SettingOverrideApproveRequest,
    SettingOverrideRejectRequest,
    SettingOverrideRequest,
    SettingOverrideResponse,
    StartRequest,
    StartResponse,
)
from app.outreach.settings import SettingsValidationError
from app.outreach.start_slots import InvalidStartSlotError

router = APIRouter(prefix="/campaigns", tags=["campaign-control"])
# Same prefix, mounted before the campaigns router in main.py (see the note there).
slots_router = APIRouter(prefix="/campaigns", tags=["campaign-control"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
CONFLICT = 409
NOT_FOUND = 404
UNPROCESSABLE = 422
BAD_GATEWAY = 502
SERVICE_UNAVAILABLE = 503
CSV_MEDIA_TYPE = "text/csv; charset=utf-8"
MAX_PAGE_SIZE = 200
MAX_ELIGIBLE_COUNT = 100_000  # an upper bound on the batch size of the slots query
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
# Only an admin decides a rep's custom sending settings (T-358).
SettingReviewer = Annotated[User, Depends(require_permission(Permission.REVIEW_SETTING_OVERRIDE))]
CampaignViewer = Annotated[User, Depends(require_permission(Permission.VIEW_CAMPAIGNS))]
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
        except ChangeNotFoundError:
            return _problem(NOT_FOUND, "change_not_found", "Changed item not found")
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
        except InvalidStartSlotError:
            return _problem(
                UNPROCESSABLE,
                "invalid_start_slot",
                "That start time is not available any more; pick one of the listed slots",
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
        except SettingOverrideBlockedError:
            return _problem(
                CONFLICT,
                "settings_override_blocked",
                "Waiting for Admin approval on custom campaign settings",
            )
        except SettingOverrideStateError:
            return _problem(
                CONFLICT,
                "settings_override_state",
                "The custom settings cannot change in this state",
            )
        except SettingsValidationError as error:
            # Fixed rule texts that never echo the submitted values.
            return JSONResponse(
                status_code=UNPROCESSABLE,
                content={
                    "detail": "The custom sending settings are not valid",
                    "code": "invalid_custom_settings",
                    "problems": error.problems,
                    "field_errors": error.field_errors,
                },
            )
        except MissingNoteError:
            return _problem(
                UNPROCESSABLE, "note_required", "A note explaining the action is required"
            )
        except RepChangesNeedSubmissionError:
            return _problem(
                CONFLICT,
                "rep_changes_need_review",
                "A rep made some of these changes; they must be submitted and reviewed",
            )
        except NoChangesToSubmitError:
            return _problem(
                CONFLICT,
                "no_changes_to_submit",
                "Nothing was edited or removed during this pause, so there is nothing to approve",
            )
        except DraftValidationFailedError as error:
            return JSONResponse(
                status_code=UNPROCESSABLE,
                content={
                    "detail": "An edited email fails the automatic checks; ask the rep to fix it",
                    "code": "draft_validation_failed",
                    "failing_drafts": error.failing_drafts,
                },
            )
        except ChangesNotApprovedError:
            return _problem(
                CONFLICT,
                "changes_not_approved",
                "Changes made while paused must be submitted and approved by an admin first",
            )
        except ApprovalPendingError:
            return _problem(
                CONFLICT, "approval_pending", "An admin must approve the changes before resuming"
            )
        except CampaignStateError:
            return _problem(
                CONFLICT, "campaign_state", "The campaign is not in a state that allows this"
            )
        except ApprovalsIncompleteError:
            return _problem(
                CONFLICT,
                "approvals_incomplete",
                "Every active lead and every pause approval must be approved before scheduling",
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
        except MailboxNotApprovedError:
            # Fixed message: no address, status or token (M7-B1, T-527).
            return _problem(
                CONFLICT,
                "mailbox_not_approved",
                "This mailbox is not approved for sending yet. An admin must approve it",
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
    response_model=SequenceApprovalRequestResponse,
    responses=RESPONSES,
)
@_map_errors
def request_approval(
    sequence_id: SequenceId,
    request: Request,
    requester: Requester,
    db: Db,
    body: ApprovalRequestBody | None = None,
) -> Any:
    """The owning rep asks the admin to approve one lead; the admins get a bell alert (T-224).

    Only that lead's status changes. Lives here because the alert comes from `notifications`,
    which `campaigns` may not import. The request and the alert are saved in one transaction.
    The optional body `note` (max 500 characters) is stored for the admin, not audited (T-247).
    """
    campaign = review.request_approval(
        db,
        requester,
        sequence_id,
        ip_address=_client_ip(request),
        commit=False,
        note=body.note if body else None,
    )
    notify_approval_requested(db, campaign)
    db.commit()
    detail = review.get_sequence(db, requester, sequence_id)
    # After the commit: a missing mailbox or queue problem only sets the notice (never fails).
    notice = queue_approval_email(
        db, ApprovalKind.LEAD_APPROVAL, campaign, requester, detail_id=sequence_id
    )
    return SequenceApprovalRequestResponse(
        **detail.model_dump(),
        email_notification_sent=notice.email_notification_sent,
        email_notification_reason=notice.reason,
    )


@router.post(
    "/{campaign_id}/request-approval",
    response_model=CampaignApprovalRequestResponse,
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
    notice = queue_approval_email(db, ApprovalKind.CAMPAIGN_APPROVAL, batch.campaign, requester)
    return CampaignApprovalRequestResponse(
        campaign=get_campaign(db, requester, campaign_id),
        changed_count=batch.changed,
        skipped_count=batch.skipped,
        email_notification_sent=notice.email_notification_sent,
        email_notification_reason=notice.reason,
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


def _override_response(
    campaign_id: uuid.UUID, view: SettingOverrideView
) -> SettingOverrideResponse:
    """Map the service's comparison view to the response model."""
    return SettingOverrideResponse(
        campaign_id=campaign_id,
        status=view.status.value if view.status else None,
        global_settings=view.global_settings,  # type: ignore[arg-type]
        custom_settings=view.custom_settings,  # type: ignore[arg-type]
        global_day_offsets=view.global_day_offsets,
        custom_day_offsets=view.custom_day_offsets,
        bounds=bounds_payload(),  # type: ignore[arg-type]
        min_gap_business_days=view.min_gap_business_days,
        person_contact_limit=view.person_contact_limit,
        reason=view.reason,
        reviewed_by_id=view.reviewed_by_id,
        reviewed_at=view.reviewed_at,
        review_note=view.review_note,
        warnings=view.warnings,
    )


@router.get(
    "/{campaign_id}/settings-override", response_model=SettingOverrideResponse, responses=RESPONSES
)
@_map_errors
def get_settings_override(campaign_id: CampaignId, viewer: CampaignViewer, db: Db) -> Any:
    """Global settings beside the campaign's override (any role that may see the campaign)."""
    return _override_response(
        campaign_id, campaign_settings.get_override_view(db, viewer, campaign_id)
    )


@router.put(
    "/{campaign_id}/settings-override",
    response_model=SettingOverrideRequestResponse,
    responses=RESPONSES,
)
@_map_errors
def put_settings_override(
    campaign_id: CampaignId,
    body: SettingOverrideRequest,
    request: Request,
    author: CampaignAuthor,
    db: Db,
) -> Any:
    """Set or replace the campaign's custom settings (owner rep, before launch).

    Also the "Re-request approval" action. The admins are alerted; drafting is not blocked.
    """
    view = campaign_settings.set_override(
        db,
        author,
        campaign_id,
        body.custom_settings,
        body.reason,
        ip_address=_client_ip(request),
    )
    answer = _override_response(campaign_id, view).model_dump()
    campaign = db.get(Campaign, campaign_id)
    # set_override has committed. A request that needs no approval (same as global settings)
    # leaves the status empty, so no email is queued for it.
    if campaign is not None and view.status is SettingOverrideStatus.PENDING_APPROVAL:
        notice = queue_approval_email(db, ApprovalKind.SETTING_OVERRIDE, campaign, author)
        answer["email_notification_sent"] = notice.email_notification_sent
        answer["email_notification_reason"] = notice.reason
    return SettingOverrideRequestResponse(**answer)


@router.delete(
    "/{campaign_id}/settings-override", response_model=SettingOverrideResponse, responses=RESPONSES
)
@_map_errors
def delete_settings_override(
    campaign_id: CampaignId, request: Request, author: CampaignAuthor, db: Db
) -> Any:
    """Revert the campaign to the global settings (owner rep, before launch)."""
    view = campaign_settings.clear_override(db, author, campaign_id, ip_address=_client_ip(request))
    return _override_response(campaign_id, view)


@router.post(
    "/{campaign_id}/settings-override/approve",
    response_model=SettingOverrideResponse,
    responses=RESPONSES,
)
@_map_errors
def approve_settings_override(
    campaign_id: CampaignId,
    request: Request,
    reviewer: SettingReviewer,
    db: Db,
    body: SettingOverrideApproveRequest | None = None,
) -> Any:
    """Approve the pending custom settings, optionally corrected by the admin (admin only)."""
    view = campaign_settings.approve_override(
        db,
        reviewer,
        campaign_id,
        body.note if body else None,
        custom_settings=body.custom_settings if body else None,
        ip_address=_client_ip(request),
    )
    return _override_response(campaign_id, view)


@router.post(
    "/{campaign_id}/settings-override/reject",
    response_model=SettingOverrideResponse,
    responses=RESPONSES,
)
@_map_errors
def reject_settings_override(
    campaign_id: CampaignId,
    body: SettingOverrideRejectRequest,
    request: Request,
    reviewer: SettingReviewer,
    db: Db,
) -> Any:
    """Reject the pending custom settings with a required note (admin only)."""
    view = campaign_settings.reject_override(
        db, reviewer, campaign_id, body.note, ip_address=_client_ip(request)
    )
    return _override_response(campaign_id, view)


@slots_router.get("/sending-defaults", response_model=SendingDefaultsResponse)
def get_sending_defaults(author: CampaignAuthor, db: Db) -> Any:
    """The global sending settings a new campaign inherits (rep), to prefill the override card."""
    values, offsets = campaign_settings.get_global_defaults(db)
    limits = campaign_settings.read_sending_limits(db)
    return SendingDefaultsResponse(
        global_settings=values,  # type: ignore[arg-type]
        global_day_offsets=offsets,
        bounds=bounds_payload(),  # type: ignore[arg-type]
        min_gap_business_days=limits.min_gap_business_days,
        person_contact_limit=limits.person_contact_limit,
    )


@slots_router.get("/available-slots", response_model=AvailableSlotsResponse)
def get_available_slots(
    author: CampaignAuthor,
    db: Db,
    mailbox_id: Annotated[uuid.UUID, Query()],
    eligible_count: Annotated[int, Query(ge=0, le=MAX_ELIGIBLE_COUNT)],
    date: Annotated[datetime.date, Query(description="The local day, YYYY-MM-DD.")],
    tz: Annotated[str | None, Query(max_length=MAX_TIMEZONE_NAME_LENGTH)] = None,
    campaign_id: Annotated[
        uuid.UUID | None,
        Query(description="The campaign being started: its approved override shapes the slots."),
    ] = None,
) -> Any:
    """The 15-minute start slots of one day that fit the sending window plus the safety buffer.

    The mailbox must be one of the caller's own (404 otherwise, like any other rep's data). The
    window, caps and send pace come from the live settings, or from the campaign's approved
    override when `campaign_id` is given; `tz` defaults to the default zone.
    """
    mailbox = db.get(Mailbox, mailbox_id)
    if mailbox is None or not is_owner(author, mailbox.owner_id):
        return _problem(NOT_FOUND, "mailbox_not_found", "Mailbox not found")
    if tz is not None and not is_valid_zone_name(tz):
        return _problem(UNPROCESSABLE, "invalid_timezone", "Not a valid time zone name")
    limits = None
    if campaign_id is not None:
        campaign = db.get(Campaign, campaign_id)
        if campaign is None or not is_owner(author, campaign.owner_id):
            return _problem(NOT_FOUND, "campaign_not_found", "Campaign not found")
        limits = campaign_settings.get_effective_campaign_settings(db, campaign)
    return start_slots.get_available_start_slots(
        db,
        mailbox_id=mailbox_id,
        eligible_lead_count=eligible_count,
        target_date=date,
        zone=load_zone(tz) if tz is not None else None,
        limits=limits,
    )


@router.post("/{campaign_id}/start", response_model=StartResponse, responses=RESPONSES)
@_map_errors
def start_campaign(
    campaign_id: CampaignId,
    request: Request,
    operator: Operator,
    db: Db,
    body: StartRequest | None = None,
) -> Any:
    """Start sending an approved campaign (owner only): plans its messages and sets it running.

    An optional `scheduled_start_at` begins sending at one of the available 15-minute slots.
    """
    result = campaign_control.start_campaign(
        db,
        operator,
        campaign_id,
        ip_address=_client_ip(request),
        scheduled_start_at=body.scheduled_start_at if body else None,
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
    campaign_id: CampaignId,
    body: PauseRequest,
    request: Request,
    operator: RunController,
    db: Db,
) -> Any:
    """Pause a running campaign (owner or admin) with a mandatory reason (T-253)."""
    result = campaign_control.pause_campaign(
        db,
        operator,
        campaign_id,
        pause_reason=body.pause_reason,
        ip_address=_client_ip(request),
    )
    return PauseResponse(status=result.status.value, held_messages=result.held_messages)


@router.post("/{campaign_id}/resume", response_model=ResumeResponse, responses=RESPONSES)
@_map_errors
def resume_campaign(
    campaign_id: CampaignId,
    request: Request,
    operator: RunController,
    db: Db,
    body: StartRequest | None = None,
) -> Any:
    """Resume a paused campaign (owner or admin); held messages are re-planned (D-015).

    An optional `scheduled_start_at` resumes at one of the available 15-minute slots.
    """
    result = campaign_control.resume_campaign(
        db,
        operator,
        campaign_id,
        ip_address=_client_ip(request),
        scheduled_start_at=body.scheduled_start_at if body else None,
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
        change_reason=body.change_reason,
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
        change_reason=body.change_reason,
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
    body: RemoveLeadRequest,
    request: Request,
    operator: RunController,
    db: Db,
) -> Any:
    """Remove the email's lead and its unsent emails (owner or admin); a reason is mandatory."""
    result = campaign_changes.remove_lead(
        db,
        operator,
        campaign_id,
        message_id,
        change_reason=body.change_reason,
        ip_address=_client_ip(request),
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


@router.get("/{campaign_id}/pause-review", response_model=PauseReviewResponse, responses=RESPONSES)
@_map_errors
def get_pause_review(
    campaign_id: CampaignId,
    viewer: Viewer,
    db: Db,
    include_unchanged: Annotated[bool, Query()] = False,
) -> Any:
    """What changed during the latest pause, with notes and the admin's decision (T-253)."""
    return campaign_changes.get_pause_review(
        db, viewer, campaign_id, include_unchanged=include_unchanged
    )


@router.post(
    "/{campaign_id}/pause-review/submit",
    response_model=SubmitChangesResponse,
    responses=RESPONSES,
)
@_map_errors
def submit_changes(
    campaign_id: CampaignId,
    body: SubmitChangesRequest,
    request: Request,
    operator: RunController,
    db: Db,
) -> Any:
    """Send the recorded changes to an admin with an overall note (owner or admin)."""
    status = campaign_changes.submit_changes(
        db,
        operator,
        campaign_id,
        body.overall_change_note,
        ip_address=_client_ip(request),
    )
    campaign = db.get(Campaign, campaign_id)
    notice = (
        queue_approval_email(db, ApprovalKind.PAUSE_CHANGES, campaign, operator)
        if campaign is not None
        else None
    )
    return SubmitChangesResponse(
        status=status.value,
        email_notification_sent=notice.email_notification_sent if notice else None,
        email_notification_reason=notice.reason if notice else None,
    )


@router.post(
    "/{campaign_id}/approve-changes",
    response_model=ApproveChangesResponse,
    responses=RESPONSES,
)
@_map_errors
def approve_changes(
    campaign_id: CampaignId,
    request: Request,
    approver: Approver,
    db: Db,
    engine: Engine,
    body: ApproveChangesRequest | None = None,
) -> Any:
    """An admin approves the changes after the nine checks re-run; the campaign stays paused."""
    status = campaign_changes.approve_changes(
        db,
        approver,
        campaign_id,
        engine,
        admin_feedback=body.admin_feedback if body else None,
        ip_address=_client_ip(request),
    )
    return ApproveChangesResponse(status=status.value)


@router.post(
    "/{campaign_id}/reject-changes",
    response_model=PauseChangesResponse,
    responses=RESPONSES,
)
@_map_errors
def reject_changes(
    campaign_id: CampaignId,
    body: RejectChangesRequest,
    request: Request,
    approver: Approver,
    db: Db,
) -> Any:
    """An admin sends the changes back with feedback; the campaign stays paused."""
    status = campaign_changes.reject_changes(
        db, approver, campaign_id, body.admin_feedback, ip_address=_client_ip(request)
    )
    return PauseChangesResponse(status=status.value)


@router.post(
    "/{campaign_id}/pause-review/changes/{change_id}/approve",
    response_model=ApproveChangesResponse,
    responses=RESPONSES,
)
@_map_errors
def approve_change(
    campaign_id: CampaignId,
    change_id: uuid.UUID,
    request: Request,
    approver: Approver,
    db: Db,
    engine: Engine,
    body: ApproveChangesRequest | None = None,
) -> Any:
    """An admin approves one changed item after the nine checks re-run on it (T-367)."""
    status = campaign_changes.approve_change(
        db,
        approver,
        campaign_id,
        change_id,
        engine,
        admin_feedback=body.admin_feedback if body else None,
        ip_address=_client_ip(request),
    )
    return ApproveChangesResponse(status=status.value)


@router.post(
    "/{campaign_id}/pause-review/changes/{change_id}/reject",
    response_model=PauseChangesResponse,
    responses=RESPONSES,
)
@_map_errors
def reject_change(
    campaign_id: CampaignId,
    change_id: uuid.UUID,
    body: RejectChangesRequest,
    request: Request,
    approver: Approver,
    db: Db,
) -> Any:
    """An admin sends one changed item back with mandatory feedback (T-367)."""
    status = campaign_changes.reject_change(
        db, approver, campaign_id, change_id, body.admin_feedback, ip_address=_client_ip(request)
    )
    return PauseChangesResponse(status=status.value)


@router.post(
    "/{campaign_id}/pause-review/admin-finalize",
    response_model=PauseChangesResponse,
    responses=RESPONSES,
)
@_map_errors
def admin_finalize_changes(
    campaign_id: CampaignId,
    request: Request,
    approver: Approver,
    db: Db,
    engine: Engine,
    body: AdminFinalizeRequest | None = None,
) -> Any:
    """An admin approves and finalizes their own pause changes in one step (T-368)."""
    status = campaign_changes.admin_finalize_changes(
        db,
        approver,
        campaign_id,
        engine,
        overall_change_note=body.overall_change_note if body else None,
        ip_address=_client_ip(request),
    )
    return PauseChangesResponse(status=status.value)
