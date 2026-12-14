"""Read-only route GET /compliance/sending-mode (T-205).

Needed so the interface can show a "test mode" notice wherever sending or sent counts appear,
driven by the real gate setting instead of fixed text. Any signed-in user may read it (it reveals
only one boolean); there is no way to change it here: the gate is switched on elsewhere, by an
admin, with its own checks and audit. A thin handler; the read lives in `sending_mode.py`. It
writes nothing, so there is no audit event.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.compliance.sending_mode import read_real_sending_enabled
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/compliance", tags=["compliance"])

Db = Annotated[Session, Depends(get_session)]
# VIEW_OWN_PROFILE is granted to every active role, i.e. "any signed-in user".
SignedIn = Annotated[User, Depends(require_permission(Permission.VIEW_OWN_PROFILE))]


class SendingModeResponse(BaseModel):
    """Whether real sending is on. Null means unknown: show neither test mode nor real mode."""

    real_sending_enabled: bool | None


@router.get("/sending-mode", response_model=SendingModeResponse)
def get_sending_mode(actor: SignedIn, db: Db) -> SendingModeResponse:
    """Return only whether real sending is switched on (false means test mode)."""
    return SendingModeResponse(real_sending_enabled=read_real_sending_enabled(db))
