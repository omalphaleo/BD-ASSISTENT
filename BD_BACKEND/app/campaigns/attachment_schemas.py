"""Response shapes of the campaign attachment endpoints (T-218).

Needed so the routes, the generated frontend client and the attachment panel agree on one
contract. Responses carry metadata only (name, type, size, hash, scan state), never file bytes
or storage keys. The limits are included so the screen shows them without hard-coding.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.campaigns.models import AttachmentScanStatus


class AttachmentResponse(BaseModel):
    """One file attached to a campaign."""

    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    # "not_scanned" until a scanner exists; it is required before real sending (D-081).
    scan_status: AttachmentScanStatus
    created_at: datetime


class AttachmentListResponse(BaseModel):
    """A campaign's files with the limits and whether they can still change."""

    items: list[AttachmentResponse]
    max_files: int
    max_total_bytes: int
    # False once the campaign is running, completed or cancelled.
    editable: bool
