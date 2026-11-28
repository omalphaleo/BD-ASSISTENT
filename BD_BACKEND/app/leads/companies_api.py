"""Company record routes under /companies (M3-B5, D-001).

Needed so the company page can show a company's facts, its generic channels and its people, and
link each person to the lead page. Thin handlers: the rules live in leads.records. Both routes
need VIEW_ALL_LEADS (every role); the service re-checks it. Errors use fixed messages. Owned by
workstream W2.
"""

import uuid
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.leads import records
from app.leads.record_schemas import (
    CompanyPeopleResponse,
    CompanyPersonResponse,
    CompanyRecordResponse,
)
from app.leads.records import CompanyNotFoundError

router = APIRouter(prefix="/companies", tags=["companies"])

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
NOT_FOUND_DETAIL = "Company not found"

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_ALL_LEADS))]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Offset = Annotated[int, Query(ge=0)]


def _not_found() -> JSONResponse:
    """The fixed 404 body."""
    return JSONResponse(status_code=404, content={"detail": NOT_FOUND_DETAIL})


@router.get(
    "/{company_id}",
    response_model=CompanyRecordResponse,
    responses={404: {"description": "No such company."}},
)
def get_company(company_id: uuid.UUID, actor: Viewer, db: Db) -> Any:
    """Show one company: facts, generic channels and how many people it has."""
    try:
        record = records.get_company_record(db, actor, company_id)
    except CompanyNotFoundError:
        return _not_found()
    return CompanyRecordResponse.from_record(record)


@router.get(
    "/{company_id}/people",
    response_model=CompanyPeopleResponse,
    responses={404: {"description": "No such company."}},
)
def list_company_people(
    company_id: uuid.UUID,
    actor: Viewer,
    db: Db,
    limit: Limit = DEFAULT_PAGE_SIZE,
    offset: Offset = 0,
) -> Any:
    """List the people of a company by name."""
    try:
        rows, total = records.list_company_people(db, actor, company_id, limit=limit, offset=offset)
    except CompanyNotFoundError:
        return _not_found()
    return CompanyPeopleResponse(
        items=[CompanyPersonResponse(**asdict(row)) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
