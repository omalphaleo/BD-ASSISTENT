"""The erase-person route: POST /people/{person_id}/erase (M3-B6).

Needed so an admin can erase a lead and all their data (D-099) from the lead page. The route
lives in the compliance module rather than in `leads/people_api.py` because the lead module may
not import compliance code other than models, contracts and eligibility; the URL is unchanged,
so the frontend and the generated client do not notice. A thin handler: the rules live in
`compliance.erasure`, which re-checks ERASE_PERSON, writes the audit event and commits. Errors
use fixed messages and never echo the submitted reason. Owned by workstream W2.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.compliance import erasure
from app.compliance.compliance_schemas import ErasePersonRequest, ErasureResponse
from app.compliance.erasure import ErasePersonNotFoundError, ErasureReasonError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/people", tags=["erasure"])

NOT_FOUND_DETAIL = "Lead not found"
ERASE_REASON_DETAIL = "A reason is required."

Db = Annotated[Session, Depends(get_session)]
Eraser = Annotated[User, Depends(require_permission(Permission.ERASE_PERSON))]


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _error(status_code: int, detail: str) -> JSONResponse:
    """A fixed-message error body."""
    return JSONResponse(status_code=status_code, content={"detail": detail})


@router.post(
    "/{person_id}/erase",
    response_model=ErasureResponse,
    responses={
        404: {"description": "No such lead."},
        422: {"description": "A reason is required."},
    },
)
def erase_person(
    person_id: uuid.UUID, body: ErasePersonRequest, request: Request, actor: Eraser, db: Db
) -> Any:
    """Erase a lead and all their data (admin only); their addresses stay opted out."""
    try:
        erasure_record, opt_outs_added = erasure.erase_person(
            db, actor, person_id, reason=body.reason, ip_address=_client_ip(request)
        )
    except ErasureReasonError:
        return _error(422, ERASE_REASON_DETAIL)
    except ErasePersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    return ErasureResponse(
        id=erasure_record.id,
        former_person_id=erasure_record.former_person_id,
        erased_at=erasure_record.erased_at,
        removed_counts={
            str(table): int(count) for table, count in erasure_record.removed_counts.items()
        },  # type: ignore[attr-defined]
        opt_outs_added=opt_outs_added,
    )
