"""Lead record routes under /people: flags, assignment, notes and contact history (M3-B2 to B4).

Needed so BD users can see, set and clear the business flags of a lead (D-101), a manager or
admin can hand out unassigned leads (D-075), anyone can read and add notes, and every rep can
see a lead's contact history and the same-account note (D-026, D-027). Thin handlers: the
rules live in leads.flags, leads.assignment, leads.notes and leads.history. Every route
declares its permission (VIEW_ALL_LEADS, SET_LEAD_STATUS_FLAG, ASSIGN_LEADS or ADD_NOTE); the
services re-check them and audit each change. Errors use fixed messages and never echo
submitted values. Fixed paths (`/unassigned`, `/owner`) come before `/{person_id}/...`. Owned
by workstream W2.
"""

import uuid
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.compliance import erasure
from app.compliance.compliance_schemas import ErasePersonRequest, ErasureResponse
from app.compliance.erasure import ErasePersonNotFoundError, ErasureReasonError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.leads import assignment, flags, history, notes, records
from app.leads.assignment import OwnerNotAssignableError
from app.leads.flags import FlagAlreadySetError, FlagNotSetError, PersonNotFoundError
from app.leads.models import LeadStatusFlagType
from app.leads.notes import NoteBodyError
from app.leads.record_schemas import (
    AddNoteRequest,
    AssignLeadOwnerRequest,
    AssignLeadOwnerResponse,
    BulkAssignOwnerRequest,
    ColleagueResponse,
    ContactEntryResponse,
    ContactHistoryResponse,
    FlagListResponse,
    NoteListResponse,
    NoteResponse,
    PersonRecordResponse,
    SameAccountResponse,
    SetFlagRequest,
    TimelineEntryResponse,
    TimelineResponse,
    UnassignedLeadResponse,
    UnassignedListResponse,
)

router = APIRouter(prefix="/people", tags=["people"])

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

NOT_FOUND_DETAIL = "Lead not found"
SOME_NOT_FOUND_DETAIL = "One or more leads were not found."
ALREADY_SET_DETAIL = "This flag is already set."
NOT_SET_DETAIL = "This flag is not set."
OWNER_DETAIL = "Choose an active user to assign the leads to."
NOTE_DETAIL = "A note must not be empty."
ERASE_REASON_DETAIL = "A reason is required."

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_ALL_LEADS))]
Flagger = Annotated[User, Depends(require_permission(Permission.SET_LEAD_STATUS_FLAG))]
Assigner = Annotated[User, Depends(require_permission(Permission.ASSIGN_LEADS))]
NoteWriter = Annotated[User, Depends(require_permission(Permission.ADD_NOTE))]
Eraser = Annotated[User, Depends(require_permission(Permission.ERASE_PERSON))]
Search = Annotated[str | None, Query(max_length=255, description="Text inside the lead")]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Offset = Annotated[int, Query(ge=0)]


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _error(status_code: int, detail: str) -> JSONResponse:
    """A fixed-message error body."""
    return JSONResponse(status_code=status_code, content={"detail": detail})


# --- Assignment and the Unassigned pool (M3-B3) ---------------------------------------------


@router.get("/unassigned", response_model=UnassignedListResponse)
def list_unassigned(
    actor: Assigner,
    db: Db,
    search: Search = None,
    limit: Limit = DEFAULT_PAGE_SIZE,
    offset: Offset = 0,
) -> Any:
    """List leads that have no owner (manager and admin)."""
    rows, total = assignment.list_unassigned(db, actor, search=search, limit=limit, offset=offset)
    return UnassignedListResponse(
        items=[
            UnassignedLeadResponse(
                id=row.id,
                first_name=row.first_name,
                last_name=row.last_name,
                title=row.title,
                company_name=row.company_name,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


_ASSIGN_ERRORS = {
    404: {"description": "A lead was not found."},
    422: {"description": "The owner is not an active user."},
}


@router.post("/owner", response_model=AssignLeadOwnerResponse, responses=_ASSIGN_ERRORS)
def assign_owner_in_bulk(
    body: BulkAssignOwnerRequest, request: Request, actor: Assigner, db: Db
) -> Any:
    """Make one user the owner of many leads, all or nothing."""
    try:
        result = assignment.assign_owner(
            db, actor, body.person_ids, body.owner_id, ip_address=_client_ip(request)
        )
    except PersonNotFoundError:
        return _error(404, SOME_NOT_FOUND_DETAIL)
    except OwnerNotAssignableError:
        return _error(422, OWNER_DETAIL)
    return AssignLeadOwnerResponse(assigned=result.assigned, unchanged=result.unchanged)


@router.post("/{person_id}/owner", response_model=AssignLeadOwnerResponse, responses=_ASSIGN_ERRORS)
def assign_owner(
    person_id: uuid.UUID, body: AssignLeadOwnerRequest, request: Request, actor: Assigner, db: Db
) -> Any:
    """Make one user the owner of one lead."""
    try:
        result = assignment.assign_owner(
            db, actor, [person_id], body.owner_id, ip_address=_client_ip(request)
        )
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    except OwnerNotAssignableError:
        return _error(422, OWNER_DETAIL)
    return AssignLeadOwnerResponse(assigned=result.assigned, unchanged=result.unchanged)


# --- Status flags (M3-B2) -------------------------------------------------------------------


@router.get(
    "/{person_id}/flags",
    response_model=FlagListResponse,
    responses={404: {"description": "No such lead."}},
)
def list_flags(person_id: uuid.UUID, actor: Viewer, db: Db) -> Any:
    """List the flags currently set on a lead."""
    try:
        rows = flags.list_flags(db, actor, person_id)
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    return FlagListResponse.from_rows(rows)


@router.post(
    "/{person_id}/flags",
    response_model=FlagListResponse,
    responses={
        404: {"description": "No such lead."},
        409: {"description": "The flag is already set."},
    },
)
def set_flag(
    person_id: uuid.UUID, body: SetFlagRequest, request: Request, actor: Flagger, db: Db
) -> Any:
    """Set a flag on a lead; answers every flag now set."""
    try:
        rows = flags.set_flag(db, actor, person_id, body.flag_type, ip_address=_client_ip(request))
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    except FlagAlreadySetError:
        return _error(409, ALREADY_SET_DETAIL)
    return FlagListResponse.from_rows(rows)


@router.delete(
    "/{person_id}/flags/{flag_type}",
    response_model=FlagListResponse,
    responses={
        404: {"description": "No such lead."},
        409: {"description": "The flag is not set."},
    },
)
def clear_flag(
    person_id: uuid.UUID,
    flag_type: LeadStatusFlagType,
    request: Request,
    actor: Flagger,
    db: Db,
) -> Any:
    """Clear a flag from a lead; answers the flags still set."""
    try:
        rows = flags.clear_flag(db, actor, person_id, flag_type, ip_address=_client_ip(request))
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    except FlagNotSetError:
        return _error(409, NOT_SET_DETAIL)
    return FlagListResponse.from_rows(rows)


# --- Notes, contact history and the same-account note (M3-B4) -------------------------------


@router.get(
    "/{person_id}/notes",
    response_model=NoteListResponse,
    responses={404: {"description": "No such lead."}},
)
def list_notes(
    person_id: uuid.UUID,
    actor: Viewer,
    db: Db,
    limit: Limit = DEFAULT_PAGE_SIZE,
    offset: Offset = 0,
) -> Any:
    """List the notes on a lead, newest first."""
    try:
        rows, total = notes.list_notes(db, actor, person_id, limit=limit, offset=offset)
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    return NoteListResponse(
        items=[NoteResponse(**asdict(row)) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{person_id}/notes",
    response_model=NoteResponse,
    status_code=201,
    responses={
        404: {"description": "No such lead."},
        422: {"description": "The note is empty."},
    },
)
def add_note(
    person_id: uuid.UUID, body: AddNoteRequest, request: Request, actor: NoteWriter, db: Db
) -> Any:
    """Add a note to a lead; any signed-in user may."""
    try:
        view = notes.add_note(db, actor, person_id, body.body, ip_address=_client_ip(request))
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    except NoteBodyError:
        return _error(422, NOTE_DETAIL)
    return NoteResponse(**asdict(view))


@router.get(
    "/{person_id}/contact-history",
    response_model=ContactHistoryResponse,
    responses={404: {"description": "No such lead."}},
)
def get_contact_history(
    person_id: uuid.UUID,
    actor: Viewer,
    db: Db,
    limit: Limit = DEFAULT_PAGE_SIZE,
    offset: Offset = 0,
) -> Any:
    """List the contacts with a lead, newest first; visible to every rep (D-026)."""
    try:
        rows, total = history.list_contact_history(db, actor, person_id, limit=limit, offset=offset)
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    return ContactHistoryResponse(
        items=[ContactEntryResponse(**asdict(row)) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{person_id}/same-account",
    response_model=SameAccountResponse,
    responses={404: {"description": "No such lead."}},
)
def get_same_account_note(person_id: uuid.UUID, actor: Viewer, db: Db) -> Any:
    """Name the colleagues already engaging this lead's company (D-027); empty means no note."""
    try:
        note = history.same_account_note(db, actor, person_id)
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    return SameAccountResponse(
        company_id=note.company_id,
        colleagues=[ColleagueResponse(**asdict(item)) for item in note.colleagues],
    )


# --- The lead page, its timeline and erase (M3-B5, M3-B6) -----------------------------------


@router.get(
    "/{person_id}",
    response_model=PersonRecordResponse,
    responses={404: {"description": "No such lead."}},
)
def get_person(person_id: uuid.UUID, actor: Viewer, db: Db) -> Any:
    """Show one lead: addresses, phones, profiles, company, owner, raw facts and opt-outs."""
    try:
        record = records.get_person_record(db, actor, person_id)
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    return PersonRecordResponse.from_record(record)


@router.get(
    "/{person_id}/timeline",
    response_model=TimelineResponse,
    responses={404: {"description": "No such lead."}},
)
def get_timeline(
    person_id: uuid.UUID,
    actor: Viewer,
    db: Db,
    limit: Limit = DEFAULT_PAGE_SIZE,
    offset: Offset = 0,
) -> Any:
    """List a lead's timeline events, newest first."""
    try:
        rows, total = records.list_timeline(db, actor, person_id, limit=limit, offset=offset)
    except PersonNotFoundError:
        return _error(404, NOT_FOUND_DETAIL)
    return TimelineResponse(
        items=[TimelineEntryResponse(**asdict(row)) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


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
