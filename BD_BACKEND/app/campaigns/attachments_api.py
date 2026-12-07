"""Attachment routes under /campaigns/{id}/attachments: list, upload, remove, download (T-218).

Needed so the owning rep and any admin can attach files to a campaign's first email. Thin
handlers: every rule lives in campaigns.attachments. Listing and downloading need VIEW_CAMPAIGNS
(a rep sees own campaigns, managers and admins all); uploading and removing need
MANAGE_CAMPAIGN_ATTACHMENTS (reps and admins) and the service re-checks ownership. Errors use
fixed messages and never echo the file name or content.
"""

import uuid
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns import attachments
from app.campaigns.attachment_rules import (
    MAX_ATTACHMENTS,
    MAX_TOTAL_BYTES,
    AttachmentRejectedError,
    AttachmentRejectionKind,
)
from app.campaigns.attachment_schemas import AttachmentListResponse, AttachmentResponse
from app.campaigns.attachments import (
    AttachmentNotFoundError,
    AttachmentsLockedError,
    AttachmentUnreadableError,
)
from app.campaigns.models import CampaignAttachment
from app.campaigns.services import CampaignNotFoundError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

# No prefix: campaigns/api.py mounts this router under /campaigns, so main.py stays unchanged.
router = APIRouter(tags=["attachments"])

CAMPAIGN_NOT_FOUND = "Campaign not found"
ATTACHMENT_NOT_FOUND = "Attachment not found"
LOCKED = "The campaign is running or finished, so its files can no longer change."
UNREADABLE = "The stored file is missing or damaged."
TOO_LARGE_DETAIL = "The file is larger than the 10 MB limit."
# Multipart boundaries and form fields on top of the largest allowed file.
FORM_OVERHEAD_BYTES = 64 * 1024
# Status codes as numbers, as in campaigns/api.py (the named constants are deprecated).
CONFLICT = 409
TOO_LARGE = 413
UNSUPPORTED = 415
UNPROCESSABLE = 422

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_CAMPAIGNS))]
Manager = Annotated[User, Depends(require_permission(Permission.MANAGE_CAMPAIGN_ATTACHMENTS))]

_REJECTION_STATUS = {
    AttachmentRejectionKind.UNSUPPORTED_TYPE: UNSUPPORTED,
    AttachmentRejectionKind.TOO_LARGE: TOO_LARGE,
    AttachmentRejectionKind.TOO_MANY: CONFLICT,
    AttachmentRejectionKind.MALFORMED: UNPROCESSABLE,
    AttachmentRejectionKind.UNSAFE_CONTENT: UNPROCESSABLE,
    AttachmentRejectionKind.CONTAINS_LINK: UNPROCESSABLE,
}
_ACTION_RESPONSES: dict[int | str, dict[str, Any]] = {
    403: {"description": "Not the campaign's owner or an admin."},
    404: {"description": "No such campaign or attachment."},
    409: {"description": "Locked, or already 5 files."},
}


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _error(status_code: int, detail: str) -> JSONResponse:
    """A fixed-message error body."""
    return JSONResponse(status_code=status_code, content={"detail": detail})


def _to_response(item: CampaignAttachment) -> AttachmentResponse:
    """The API shape of one stored attachment (metadata only)."""
    return AttachmentResponse(
        id=item.id,
        filename=item.filename,
        content_type=item.content_type,
        size_bytes=item.size_bytes,
        sha256=item.sha256,
        scan_status=item.scan_status,
        created_at=item.created_at,
    )


def _reject_oversized_body(content_length: Annotated[int | None, Header()] = None) -> None:
    """Refuse a body larger than any allowed file before it is buffered (413)."""
    if content_length is not None and content_length > MAX_TOTAL_BYTES + FORM_OVERHEAD_BYTES:
        raise HTTPException(status_code=TOO_LARGE, detail=TOO_LARGE_DETAIL)


@router.get(
    "/{campaign_id}/attachments",
    response_model=AttachmentListResponse,
    responses={404: _ACTION_RESPONSES[404]},
)
def list_campaign_attachments(campaign_id: uuid.UUID, viewer: Viewer, db: Db) -> Any:
    """The campaign's files, with the limits and whether they can still change."""
    try:
        listing = attachments.list_attachments(db, viewer, campaign_id)
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
    return AttachmentListResponse(
        items=[_to_response(item) for item in listing.items],
        max_files=MAX_ATTACHMENTS,
        max_total_bytes=MAX_TOTAL_BYTES,
        editable=listing.editable,
    )


@router.post(
    "/{campaign_id}/attachments",
    response_model=AttachmentResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        **_ACTION_RESPONSES,
        413: {"description": "The files would exceed 10 MB in total."},
        415: {"description": "Not a PDF, DOCX, XLSX, PPTX, PNG or JPG file."},
        422: {"description": "Unsafe or damaged content, or a link inside the file."},
    },
)
async def upload_campaign_attachment(
    campaign_id: uuid.UUID,
    request: Request,
    manager: Manager,
    db: Db,
    file: Annotated[UploadFile, File()],
    _size_guard: Annotated[None, Depends(_reject_oversized_body)],
) -> Any:
    """Attach one file to the campaign's first email; clears the admin sign-off."""
    content = await file.read(MAX_TOTAL_BYTES + 1)
    try:
        item = await run_in_threadpool(
            attachments.add_attachment,
            db,
            manager,
            campaign_id,
            file.filename or "",
            content,
            ip_address=_client_ip(request),
        )
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
    except AttachmentsLockedError:
        return _error(CONFLICT, LOCKED)
    except AttachmentRejectedError as error:
        return _error(_REJECTION_STATUS[error.kind], error.message)
    return _to_response(item)


@router.delete(
    "/{campaign_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=_ACTION_RESPONSES,
)
def remove_campaign_attachment(
    campaign_id: uuid.UUID, attachment_id: uuid.UUID, request: Request, manager: Manager, db: Db
) -> Response:
    """Remove one file; clears the admin sign-off. Emails not yet sent stop carrying it."""
    try:
        attachments.remove_attachment(
            db, manager, campaign_id, attachment_id, ip_address=_client_ip(request)
        )
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
    except AttachmentNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, ATTACHMENT_NOT_FOUND)
    except AttachmentsLockedError:
        return _error(CONFLICT, LOCKED)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{campaign_id}/attachments/{attachment_id}/download",
    responses={
        200: {"description": "The file.", "content": {"application/octet-stream": {}}},
        404: _ACTION_RESPONSES[404],
    },
)
def download_campaign_attachment(
    campaign_id: uuid.UUID, attachment_id: uuid.UUID, viewer: Viewer, db: Db
) -> Any:
    """Download one file as an attachment (never rendered in the browser)."""
    try:
        item = attachments.get_attachment(db, viewer, campaign_id, attachment_id)
        content = attachments.read_attachment_bytes(item)
    except CampaignNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, CAMPAIGN_NOT_FOUND)
    except AttachmentNotFoundError:
        return _error(status.HTTP_404_NOT_FOUND, ATTACHMENT_NOT_FOUND)
    except AttachmentUnreadableError:
        return _error(status.HTTP_404_NOT_FOUND, UNREADABLE)
    return Response(
        content=content,
        media_type=item.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{item.filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
