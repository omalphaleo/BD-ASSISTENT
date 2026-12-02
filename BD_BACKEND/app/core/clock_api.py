"""Test clock routes under /test-clock: read, set, advance, reset (M5-A2).

Needed so an admin can shift the application clock for demos and tests (follow-ups, cooling-off)
and nobody else can: every route needs MANAGE_TEST_CLOCK (admin only, reads too) and the service
re-checks it. Handlers are thin; the rules live in clock_service.py. Answers use fixed messages:
409 `real_sending_active` (changes are blocked while real sending is on, decision record 0002),
422 `offset_out_of_range` (outside 0 to 365 days) or `invalid_advance` (not a positive amount).
The clock refresh the other processes need happens inside the service calls.
"""

import functools
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core import clock_service
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session

router = APIRouter(prefix="/test-clock", tags=["test-clock"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
CONFLICT = 409
UNPROCESSABLE = 422
# Upper bounds that keep a single request from overflowing before the 365-day range check.
MAX_ADVANCE_DAYS = 366
MAX_ADVANCE_HOURS = MAX_ADVANCE_DAYS * 24
MAX_ADVANCE_MINUTES = MAX_ADVANCE_HOURS * 60

Db = Annotated[Session, Depends(get_session)]
ClockAdmin = Annotated[User, Depends(require_permission(Permission.MANAGE_TEST_CLOCK))]


class ClockStateResponse(BaseModel):
    """The clock as the admin screen needs it."""

    offset_seconds: int
    shifted: bool
    current_time: datetime
    real_time: datetime
    max_offset_days: int
    changes_allowed: bool


class ClockSetRequest(BaseModel):
    """Absolute offset in seconds (the service enforces 0 to 365 days)."""

    offset_seconds: int


class ClockAdvanceRequest(BaseModel):
    """Amount to move the clock forward; the parts are added together and must total > 0."""

    days: int = Field(default=0, ge=0, le=MAX_ADVANCE_DAYS)
    hours: int = Field(default=0, ge=0, le=MAX_ADVANCE_HOURS)
    minutes: int = Field(default=0, ge=0, le=MAX_ADVANCE_MINUTES)


class ClockProblemResponse(BaseModel):
    """Fixed-message error body: a human `detail` and a machine `code`."""

    detail: str
    code: str


PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    CONFLICT: {"model": ClockProblemResponse, "description": "Real sending is on."},
    UNPROCESSABLE: {"model": ClockProblemResponse, "description": "The amount is not allowed."},
}


def _problem(status: int, code: str, detail: str) -> JSONResponse:
    """A fixed-message error body; it never echoes what was sent."""
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def _map_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn the service's errors into fixed-message 409 and 422 answers."""

    @functools.wraps(handler)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return handler(*args, **kwargs)
        except clock_service.RealSendingActiveError:
            return _problem(
                CONFLICT, "real_sending_active", "The clock cannot change while real sending is on"
            )
        except clock_service.OffsetOutOfRangeError:
            return _problem(
                UNPROCESSABLE, "offset_out_of_range", "The offset must be 0 to 365 days"
            )
        except clock_service.InvalidAdvanceError:
            return _problem(UNPROCESSABLE, "invalid_advance", "Advance by a positive amount")

    return wrapper


def _response(state: clock_service.ClockState) -> ClockStateResponse:
    """Map the service's state to the response model."""
    return ClockStateResponse(**state.__dict__)


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


@router.get("", response_model=ClockStateResponse)
def get_clock(admin: ClockAdmin, db: Db) -> ClockStateResponse:
    """The current clock offset and whether it may be changed (admin only)."""
    return _response(clock_service.get_state(db, admin))


@router.put("", response_model=ClockStateResponse, responses=PROBLEM_RESPONSES)
@_map_errors
def put_clock(body: ClockSetRequest, request: Request, admin: ClockAdmin, db: Db) -> Any:
    """Set the offset to an absolute number of seconds, 0 to 365 days (admin only)."""
    return _response(
        clock_service.set_offset(db, admin, body.offset_seconds, ip_address=_client_ip(request))
    )


@router.post("/advance", response_model=ClockStateResponse, responses=PROBLEM_RESPONSES)
@_map_errors
def advance_clock(body: ClockAdvanceRequest, request: Request, admin: ClockAdmin, db: Db) -> Any:
    """Move the clock forward by days, hours and minutes (admin only)."""
    return _response(
        clock_service.advance(
            db,
            admin,
            days=body.days,
            hours=body.hours,
            minutes=body.minutes,
            ip_address=_client_ip(request),
        )
    )


@router.post("/reset", response_model=ClockStateResponse, responses=PROBLEM_RESPONSES)
@_map_errors
def reset_clock(request: Request, admin: ClockAdmin, db: Db) -> Any:
    """Put the clock back to real time (admin only)."""
    return _response(clock_service.reset(db, admin, ip_address=_client_ip(request)))
