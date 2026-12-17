"""Route for the "Preview as recipient" button of the review page (T-527).

Needed so the review screen can show the saved draft as it will arrive (logo, styled signature,
footer). A thin wrapper over draft_preview.py: the same VIEW_CAMPAIGNS permission as the review
routes, fixed error messages, read-only. It lives in `mail` because campaigns must not import
mail. The HTML must be shown only in a sandboxed iframe, never injected raw.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns.review import SequenceNotFoundError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.mail import draft_preview
from app.mail.draft_preview import PreviewEmailNotFoundError, PreviewNotReadyError
from app.mail.schemas import DraftPreviewResponse, OutboxProblemResponse

router = APIRouter(prefix="/sequences", tags=["sequences"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
NOT_FOUND = 404
CONFLICT = 409
MIN_STEP = 1
MAX_STEP = 3

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_CAMPAIGNS))]


@router.get(
    "/{sequence_id}/emails/{step}/preview",
    response_model=DraftPreviewResponse,
    responses={
        NOT_FOUND: {
            "model": OutboxProblemResponse,
            "description": "No such sequence or email, or another rep's.",
        },
        CONFLICT: {"model": OutboxProblemResponse, "description": "The draft has no text yet."},
    },
)
def preview_email(
    sequence_id: Annotated[uuid.UUID, Path()],
    step: Annotated[int, Path(ge=MIN_STEP, le=MAX_STEP)],
    viewer: Viewer,
    db: Db,
) -> Any:
    """The saved draft as the recipient will see it (show the HTML only in a sandboxed iframe)."""
    try:
        return draft_preview.preview_email(db, viewer, sequence_id, step)
    except (SequenceNotFoundError, PreviewEmailNotFoundError):
        return JSONResponse(
            status_code=NOT_FOUND,
            content={"detail": "Email not found", "code": "email_not_found"},
        )
    except PreviewNotReadyError:
        return JSONResponse(
            status_code=CONFLICT,
            content={"detail": "This email has no text yet", "code": "no_text"},
        )
