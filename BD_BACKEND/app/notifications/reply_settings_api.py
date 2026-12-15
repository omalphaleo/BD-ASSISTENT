"""Reply settings routes under /admin/reply-settings.

Needed so the admin can read and update the confidence threshold and SLA settings through the
existing mounted router. Validation, version checks, auditing, and the transaction live in the
reply_settings service rather than in these thin handlers.
"""

import functools
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.notifications import reply_settings
from app.notifications.schemas import ReplySettingsResponse, ReplySettingsUpdate
from app.outreach.settings import SettingsValidationError, VersionConflictError

router = APIRouter(prefix="/admin/reply-settings", tags=["reply-settings"])

CONFLICT = 409
UNPROCESSABLE = 422
Db = Annotated[Session, Depends(get_session)]
Admin = Annotated[User, Depends(require_permission(Permission.MANAGE_REPLY_SETTINGS))]


def _client_ip(request: Request) -> str | None:
    """Return the request client address for the audit record when available."""
    return request.client.host if request.client else None


def _problem(status: int, code: str, detail: str, **extra: Any) -> JSONResponse:
    """Return a fixed error body without echoing submitted settings."""
    return JSONResponse(status_code=status, content={"detail": detail, "code": code, **extra})


def _map_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Map service validation, warning, and version errors to the API contract."""

    @functools.wraps(handler)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return handler(*args, **kwargs)
        except SettingsValidationError as error:
            return _problem(
                UNPROCESSABLE,
                "invalid_value",
                "A reply setting is not valid",
                problems=error.problems,
                field_errors=error.field_errors,
            )
        except VersionConflictError:
            return _problem(CONFLICT, "version_conflict", "The settings changed; reload and retry")
        except reply_settings.ReplySettingsWarningError as error:
            return _problem(
                CONFLICT,
                "warning_confirmation_required",
                "The confidence threshold is unusually low or high; confirm to save",
                warnings=error.warnings,
            )

    return wrapper


def _response(state: reply_settings.ReplySettingsState) -> ReplySettingsResponse:
    """Map the service state to the public API shape."""
    return ReplySettingsResponse(
        confidence_threshold=float(state.confidence_threshold),
        sla_business_hours_end=state.sla_business_hours_end,
        sla_reminder_interval_minutes=state.sla_reminder_interval_minutes,
        sla_timezone=state.sla_timezone,
        versions={
            "confidence_threshold": state.versions[reply_settings.CONFIDENCE_KEY],
            "sla_business_hours_end": state.versions[reply_settings.SLA_CLOSE_KEY],
            "sla_reminder_interval_minutes": state.versions[reply_settings.SLA_INTERVAL_KEY],
        },
        bounds=reply_settings.bounds_payload(),
    )


@router.get("", response_model=ReplySettingsResponse)
def get_reply_settings(viewer: Admin, db: Db) -> ReplySettingsResponse:
    """Return effective reply settings, versions, bounds, and timezone context."""
    return _response(reply_settings.read_reply_settings(db))


@router.put("", response_model=ReplySettingsResponse)
@_map_errors
def put_reply_settings(
    body: ReplySettingsUpdate,
    request: Request,
    viewer: Admin,
    db: Db,
) -> ReplySettingsResponse:
    """Validate and atomically save the complete reply-settings form."""
    state = reply_settings.update_reply_settings(
        db,
        viewer,
        confidence_threshold=body.confidence_threshold,
        sla_business_hours_end=body.sla_business_hours_end,
        sla_reminder_interval_minutes=body.sla_reminder_interval_minutes,
        versions={
            reply_settings.CONFIDENCE_KEY: body.versions.confidence_threshold,
            reply_settings.SLA_CLOSE_KEY: body.versions.sla_business_hours_end,
            reply_settings.SLA_INTERVAL_KEY: body.versions.sla_reminder_interval_minutes,
        },
        confirm_warnings=body.confirm_warnings,
        ip_address=_client_ip(request),
    )
    return _response(state)
