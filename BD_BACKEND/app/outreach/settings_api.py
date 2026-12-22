"""Sending settings routes under /sending: limits, test recipients, mailboxes, default zone.

Needed so an admin can read and change the sending limits (D-083), the test-recipient list
(D-081), the mailboxes the app sends from (D-002) and the default time zone for leads with
none (M5-A3, D-014), and nobody else can. Thin handlers: the
rules live in settings.py and mailboxes.py. Writes need MANAGE_SENDING_LIMITS or
MANAGE_MAILBOXES (admin only); GET /limits and GET /default-timezone need VIEW_SENDING_LIMITS
so a rep sees them read-only (T-547). Each service re-checks its permission, except
GET /sending/own-mailboxes, which a rep (CREATE_CAMPAIGN) uses to see only their own mailboxes
when choosing a campaign's sender. Errors use fixed
messages that never echo what was sent: 404 unknown mailbox, 409 `version_conflict` (stale
screen), `limit_conflict` (confirm needed), `address_taken`, `mailbox_in_use` or
`mailbox_disconnected`, and 422 for broken rules.
"""

import functools
import uuid
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns.setting_rules import bounds_payload
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.outreach import mailboxes, settings
from app.outreach.models import Mailbox
from app.outreach.schemas import (
    DefaultTimezoneResponse,
    DefaultTimezoneUpdate,
    LimitsResponse,
    LimitsUpdate,
    LimitValues,
    MailboxCreate,
    MailboxListResponse,
    MailboxResponse,
    MailboxUpdate,
    OwnMailboxListResponse,
    OwnMailboxResponse,
    SendingProblemResponse,
    TestRecipientsResponse,
    TestRecipientsUpdate,
)

router = APIRouter(prefix="/sending", tags=["sending-settings"])

# HTTP codes as numbers: named constants were renamed between Starlette versions.
CONFLICT = 409
UNPROCESSABLE = 422
NOT_FOUND = 404

Db = Annotated[Session, Depends(get_session)]
LimitsAdmin = Annotated[User, Depends(require_permission(Permission.MANAGE_SENDING_LIMITS))]
# Rep and admin may read the limits and the default zone; only LimitsAdmin may write (T-547).
LimitsViewer = Annotated[User, Depends(require_permission(Permission.VIEW_SENDING_LIMITS))]
MailboxAdmin = Annotated[User, Depends(require_permission(Permission.MANAGE_MAILBOXES))]
# The one non-admin route here: a rep lists their own mailboxes to pick a campaign's sender.
CampaignAuthor = Annotated[User, Depends(require_permission(Permission.CREATE_CAMPAIGN))]

PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    CONFLICT: {"model": SendingProblemResponse, "description": "Stale version, or confirm needed."},
    UNPROCESSABLE: {"model": SendingProblemResponse, "description": "A value breaks a rule."},
}
MAILBOX_RESPONSES: dict[int | str, dict[str, Any]] = {
    **PROBLEM_RESPONSES,
    NOT_FOUND: {"description": "No mailbox has that id."},
}


def _client_ip(request: Request) -> str | None:
    """Client address for the audit event, if known."""
    return request.client.host if request.client else None


def _problem(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    """A fixed-message error body; `extra` carries warning codes or rule texts, never input."""
    return JSONResponse(status_code=status, content={"detail": detail, "code": code, **extra})


def _map_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Turn the services' errors into fixed-message 404, 409 and 422 answers."""

    @functools.wraps(handler)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return handler(*args, **kwargs)
        except settings.SettingsValidationError as error:
            return _problem(
                UNPROCESSABLE,
                "invalid_value",
                "A value breaks a rule",
                problems=error.problems,
                field_errors=error.field_errors,
            )
        except settings.VersionConflictError:
            return _problem(CONFLICT, "version_conflict", "The settings changed; reload and retry")
        except settings.LimitConflictError as error:
            return _problem(
                CONFLICT,
                "limit_conflict",
                "The limits conflict; confirm to save",
                warnings=error.warnings,
            )
        except mailboxes.MailboxNotFoundError:
            return _problem(NOT_FOUND, "mailbox_not_found", "Mailbox not found")
        except mailboxes.MailboxAddressError:
            return _problem(UNPROCESSABLE, "invalid_address", "The address is not valid")
        except mailboxes.MailboxOwnerError:
            return _problem(UNPROCESSABLE, "invalid_owner", "The owner must be an active user")
        except mailboxes.MailboxAddressTakenError:
            return _problem(CONFLICT, "address_taken", "A mailbox with that address exists")
        except mailboxes.MailboxInUseError:
            return _problem(
                CONFLICT, "mailbox_in_use", "A running or paused campaign uses this mailbox"
            )
        except mailboxes.MailboxDisconnectedError:
            return _problem(CONFLICT, "mailbox_disconnected", mailboxes.DISCONNECTED_MESSAGE)

    return wrapper


def _limits_response(state: settings.LimitsState) -> LimitsResponse:
    """Map the service's limits and versions to the response model."""
    return LimitsResponse(
        values=LimitValues(**asdict(state.limits)),
        versions=state.versions,
        bounds=bounds_payload(),  # type: ignore[arg-type]
    )


# --- Limits ---


@router.get("/limits", response_model=LimitsResponse)
def get_limits(viewer: LimitsViewer, db: Db) -> LimitsResponse:
    """The effective sending limits and their versions (rep read-only, admin)."""
    return _limits_response(settings.get_limits(db, viewer))


@router.put("/limits", response_model=LimitsResponse, responses=PROBLEM_RESPONSES)
@_map_errors
def put_limits(body: LimitsUpdate, request: Request, admin: LimitsAdmin, db: Db) -> Any:
    """Save the whole limits form (admin only); conflicting values need `confirm_conflicts`."""
    state = settings.update_limits(
        db,
        admin,
        body.values.model_dump(),
        body.versions,
        confirm_conflicts=body.confirm_conflicts,
        ip_address=_client_ip(request),
    )
    return _limits_response(state)


# --- Test recipients ---


@router.get("/test-recipients", response_model=TestRecipientsResponse)
def get_test_recipients(admin: LimitsAdmin, db: Db) -> TestRecipientsResponse:
    """The test-recipient allow-list and its version (admin only)."""
    state = settings.get_test_recipients(db, admin)
    return TestRecipientsResponse(addresses=list(state.addresses), version=state.version)


@router.put("/test-recipients", response_model=TestRecipientsResponse, responses=PROBLEM_RESPONSES)
@_map_errors
def put_test_recipients(
    body: TestRecipientsUpdate, request: Request, admin: LimitsAdmin, db: Db
) -> Any:
    """Replace the whole allow-list (admin only); exact addresses, no domains."""
    state = settings.update_test_recipients(
        db, admin, body.addresses, body.version, ip_address=_client_ip(request)
    )
    return TestRecipientsResponse(addresses=list(state.addresses), version=state.version)


# --- Default time zone (M5-A3) ---


@router.get("/default-timezone", response_model=DefaultTimezoneResponse)
def get_default_timezone(viewer: LimitsViewer, db: Db) -> DefaultTimezoneResponse:
    """The global default zone for leads and reps that have none, and its version (rep, admin)."""
    state = settings.get_default_timezone(db, viewer)
    return DefaultTimezoneResponse(name=state.name, version=state.version)


@router.put(
    "/default-timezone", response_model=DefaultTimezoneResponse, responses=PROBLEM_RESPONSES
)
@_map_errors
def put_default_timezone(
    body: DefaultTimezoneUpdate, request: Request, admin: LimitsAdmin, db: Db
) -> Any:
    """Save the default zone (admin only); the name must be an exact IANA zone name."""
    state = settings.update_default_timezone(
        db, admin, body.name, body.version, ip_address=_client_ip(request)
    )
    return DefaultTimezoneResponse(name=state.name, version=state.version)


# --- Mailboxes ---


@router.get("/own-mailboxes", response_model=OwnMailboxListResponse)
def list_own_mailboxes(
    rep: CampaignAuthor, db: Db, include_unapproved: bool = False
) -> OwnMailboxListResponse:
    """The calling rep's own active mailboxes: the choices when creating a campaign (rep only).

    Only mailboxes approved for sending by default; `include_unapproved=true` also returns the
    rest, each with its `connection_status` (M7-B1).
    """
    items = [
        OwnMailboxResponse.model_validate(m)
        for m in mailboxes.list_own_mailboxes(db, rep, include_unapproved=include_unapproved)
    ]
    return OwnMailboxListResponse(items=items)


def _mailbox_responses(db: Session, rows: list[Mailbox]) -> list[MailboxResponse]:
    """Admin responses for the rows, each marked when its owner disconnected it."""
    disconnected = mailboxes.disconnected_ids(db, rows)
    return [
        MailboxResponse.model_validate(row).model_copy(
            update={"is_disconnected": row.id in disconnected}
        )
        for row in rows
    ]


@router.get("/mailboxes", response_model=MailboxListResponse)
def list_mailboxes(admin: MailboxAdmin, db: Db) -> MailboxListResponse:
    """Every mailbox, oldest first (admin only)."""
    items = _mailbox_responses(db, mailboxes.list_mailboxes(db, admin))
    return MailboxListResponse(items=items)


@router.post(
    "/mailboxes", response_model=MailboxResponse, status_code=201, responses=MAILBOX_RESPONSES
)
@_map_errors
def create_mailbox(body: MailboxCreate, request: Request, admin: MailboxAdmin, db: Db) -> Any:
    """Add a mailbox (admin only)."""
    mailbox = mailboxes.create_mailbox(
        db,
        admin,
        body.address,
        display_name=body.display_name,
        owner_id=body.owner_id,
        is_active=body.is_active,
        ip_address=_client_ip(request),
    )
    return MailboxResponse.model_validate(mailbox)


@router.patch(
    "/mailboxes/{mailbox_id}", response_model=MailboxResponse, responses=MAILBOX_RESPONSES
)
@_map_errors
def update_mailbox(
    mailbox_id: uuid.UUID, body: MailboxUpdate, request: Request, admin: MailboxAdmin, db: Db
) -> Any:
    """Change a mailbox's display name, owner or active flag (admin only)."""
    changes = mailboxes.MailboxChanges(
        display_name=body.display_name,
        owner_id=body.owner_id,
        is_active=body.is_active,
        set_fields=frozenset(body.model_fields_set),
    )
    mailbox = mailboxes.update_mailbox(
        db, admin, mailbox_id, changes, ip_address=_client_ip(request)
    )
    return _mailbox_responses(db, [mailbox])[0]
