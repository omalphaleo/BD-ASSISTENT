"""POST /content/ai-assist-section: AI help for the voice and profile cards (M4, FIELD_ASSIST@5).

Needed so an admin can ask the AI to write the ticked boxes of the voice or one profile from one
instruction. Lives in app/ai (not in content/config_api.py) because content sits below ai and may
not import it; main.py mounts this router next to the content one so the URL still reads
/content/.... Thin handler: the rules live in ai.field_assist. Needs EDIT_CONTENT_CONFIG (admin
only) because it fills boxes that only an admin may save; nothing is saved or audited here.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.ai import field_assist
from app.ai.adapter import AiInvalidOutputError, AiProvider, AiUnavailableError, build_provider
from app.ai.field_assist import (
    SectionAssistRequest,
    SectionAssistResponse,
    UnclearInstructionError,
)
from app.config import get_settings
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/content", tags=["content"])

# HTTP 502 and 503 as numbers: the status-name constants were renamed between Starlette versions.
BAD_GATEWAY = 502
BAD_REQUEST = 400
SERVICE_UNAVAILABLE = 503
AI_UNAVAILABLE_MESSAGE = "AI assist is unavailable right now. You can write the text yourself."
AI_UNUSABLE_MESSAGE = "The AI answer could not be used. Try rephrasing your instruction."

Db = Annotated[Session, Depends(get_session)]
Editor = Annotated[User, Depends(require_permission(Permission.EDIT_CONTENT_CONFIG))]


def get_ai_provider() -> AiProvider:
    """Dependency: the configured AI provider, or a 503 when AI is not set up.

    Tests replace it with a FakeProvider through app.dependency_overrides.
    """
    try:
        return build_provider(get_settings())
    except AiUnavailableError as error:
        raise HTTPException(
            status_code=SERVICE_UNAVAILABLE, detail=AI_UNAVAILABLE_MESSAGE
        ) from error


Provider = Annotated[AiProvider, Depends(get_ai_provider)]


@router.post(
    "/ai-assist-section",
    response_model=SectionAssistResponse,
    responses={
        502: {"description": "The AI answered, but not in a usable format."},
        503: {"description": "AI is not configured, or did not answer."},
    },
)
def ai_assist_section(
    body: SectionAssistRequest, editor: Editor, db: Db, provider: Provider
) -> SectionAssistResponse:
    """Generate or refine the ticked boxes of the voice or one profile (admin only; not saved).

    One AI call writes all target fields together. The texts go back to the screen, where the
    admin reviews them and presses Save, so the normal save path (length rules, version
    history, audit) still applies to them.
    """
    try:
        return field_assist.assist_section(db, body, provider=provider, settings=get_settings())
    except UnclearInstructionError as error:
        # 400 with a fixed message: the screen shows it as is and leaves every box unchanged.
        raise HTTPException(status_code=BAD_REQUEST, detail=str(error)) from error
    except AiUnavailableError as error:
        raise HTTPException(
            status_code=SERVICE_UNAVAILABLE, detail=AI_UNAVAILABLE_MESSAGE
        ) from error
    except AiInvalidOutputError as error:
        raise HTTPException(status_code=BAD_GATEWAY, detail=AI_UNUSABLE_MESSAGE) from error
