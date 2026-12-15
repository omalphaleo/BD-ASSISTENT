"""Dashboard and bell routes under /notifications (M5-A10).

Needed so every role can open the activity page (own figures for a rep, team totals for a
manager or admin, D-102) and the header bell can list and clear the signed-in user's alerts.
Thin handlers over dashboard.py and services.py. All four routes need VIEW_DASHBOARD (M5-A10
decision 6); alerts are object-scoped in the service, so another user's alert is a plain 404.
Marking read is not audited: it is low-sensitivity and m5.md section 7 lists no event for it.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.notifications import dashboard, services
from app.notifications.models import NotificationType
from app.notifications.schemas import (
    DashboardResponse,
    MarkAllReadResponse,
    NotificationItem,
    NotificationListResponse,
    NotificationProblemResponse,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])

# HTTP code as a number: named constants were renamed between Starlette versions.
NOT_FOUND = 404
MAX_LIST_LIMIT = 100

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_DASHBOARD))]


@router.get("/dashboard", response_model=DashboardResponse)
def get_dashboard(viewer: Viewer, db: Db) -> Any:
    """The activity figures: a rep's own, or team totals for a manager or admin."""
    return dashboard.get_dashboard(db, viewer)


@router.get("", response_model=NotificationListResponse)
def list_notifications(
    viewer: Viewer,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=MAX_LIST_LIMIT)] = services.DEFAULT_LIST_LIMIT,
    notification_type: Annotated[
        NotificationType | None, Query(alias="type")
    ] = None,
) -> Any:
    """The caller's newest alerts and the number still unread."""
    items, unread_count = services.list_notifications(
        db, viewer, limit=limit, notification_type=notification_type
    )
    return NotificationListResponse(
        items=[NotificationItem.model_validate(item) for item in items],
        unread_count=unread_count,
    )


@router.post(
    "/read-all",
    response_model=MarkAllReadResponse,
)
def mark_all_read(viewer: Viewer, db: Db) -> Any:
    """Mark every unread alert of the caller read."""
    updated = services.mark_all_read(db, viewer)
    return MarkAllReadResponse(updated=updated)


@router.post(
    "/{notification_id}/read",
    response_model=NotificationItem,
    responses={
        NOT_FOUND: {
            "model": NotificationProblemResponse,
            "description": "No such alert, or it belongs to another user.",
        }
    },
)
def mark_notification_read(
    notification_id: Annotated[uuid.UUID, Path()], viewer: Viewer, db: Db
) -> Any:
    """Mark one alert of the caller read (idempotent)."""
    try:
        notification = services.mark_read(db, viewer, notification_id)
    except services.NotificationNotFoundError:
        return JSONResponse(
            status_code=NOT_FOUND,
            content={"detail": "Notification not found", "code": "notification_not_found"},
        )
    return NotificationItem.model_validate(notification)
