"""The "why can't I contact this person?" route: GET /people/{person_id}/eligibility (M3-B7).

Needed so the lead page can show whether one lead may be contacted and, if not, every reason
(opted out, replied, cooling off, ...), using the single eligibility service (D-066, D-073). The
route lives in the compliance module rather than in `leads/people_api.py` because the lead
module must not import compliance code other than models, contracts and eligibility, and the
two M3 lanes must not import each other (`test_eligibility_imports.py`,
`test_m3_lane_isolation.py`). It only reads: the service writes nothing, so there is no audit
event. A thin handler; errors use fixed messages. Owned by workstream W2 (integration step I1).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.compliance import eligibility
from app.compliance.compliance_schemas import EligibilityResponse
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.leads.models import Person

router = APIRouter(prefix="/people", tags=["eligibility"])

NOT_FOUND_DETAIL = "Lead not found"

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_ALL_LEADS))]


@router.get(
    "/{person_id}/eligibility",
    response_model=EligibilityResponse,
    responses={404: {"description": "No such lead."}},
)
def get_eligibility(
    person_id: uuid.UUID, actor: Viewer, db: Db
) -> EligibilityResponse | JSONResponse:
    """Say whether a lead may be contacted, listing every reason that blocks contact."""
    person = db.get(Person, person_id)
    if person is None:
        return JSONResponse(status_code=404, content={"detail": NOT_FOUND_DETAIL})
    result = eligibility.check_eligibility(db, person, eligibility.build_context(db))
    return EligibilityResponse(
        eligible=result.eligible,
        reasons=[str(reason) for reason in result.reasons],
        warnings=[str(warning) for warning in result.warnings],
    )
