"""GET /campaigns/{campaign_id}/activity: the campaign's full history (T-537).

Needed so the Activity tab can read one merged, paged, filterable timeline. Thin handler: the
rules and the role scoping are in timeline.py. Needs VIEW_OUTBOX; another rep's campaign answers
404 exactly like the campaign detail. Lives in `mail` (not `outreach`) because replies and
bounces are `mail` tables and `outreach` may not import them.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.campaigns.services import CampaignNotFoundError
from app.core.models import User
from app.core.permissions import Permission, require_permission
from app.db import get_session
from app.mail import timeline
from app.mail.timeline_schemas import TimelineGroup, TimelineResponse

router = APIRouter(prefix="/campaigns", tags=["campaign-activity"])

NOT_FOUND = 404

Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[User, Depends(require_permission(Permission.VIEW_OUTBOX))]


@router.get(
    "/{campaign_id}/activity",
    response_model=TimelineResponse,
    responses={NOT_FOUND: {"description": "No such campaign, or another rep's."}},
)
def get_activity(
    campaign_id: Annotated[uuid.UUID, Path()],
    viewer: Viewer,
    db: Db,
    group: Annotated[TimelineGroup, Query()] = TimelineGroup.ALL,
    limit: Annotated[int, Query(ge=1, le=timeline.MAX_LIMIT)] = timeline.DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    """The merged history of the campaign, newest first, optionally one tab's group."""
    try:
        return timeline.get_timeline(
            db, viewer, campaign_id, group=group, limit=limit, offset=offset
        )
    except CampaignNotFoundError:
        return JSONResponse(
            status_code=NOT_FOUND,
            content={"detail": "Campaign not found", "code": "campaign_not_found"},
        )
