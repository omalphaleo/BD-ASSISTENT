"""Campaign activity timeline: merge the event sources into one newest-first, paged list.

Needed so the Activity tab shows the whole history of a campaign, from creation to the last
follow-up, with one read call (T-537). Reuses the campaign-detail visibility (a rep sees only
own campaigns, managers and admins read all) and writes nothing.
"""

import uuid
from typing import Final

from sqlalchemy.orm import Session

from app.core.models import User
from app.core.permissions import Permission
from app.mail import timeline_sources as sources
from app.mail.timeline_schemas import TimelineEntry, TimelineGroup, TimelineResponse
from app.outreach.progress import load_visible_campaign

DEFAULT_LIMIT: Final = 50
MAX_LIMIT: Final = 200


def get_timeline(
    db: Session,
    viewer: User,
    campaign_id: uuid.UUID,
    *,
    group: TimelineGroup = TimelineGroup.ALL,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> TimelineResponse:
    """One page of the campaign's history, newest first.

    Each source returns its newest `offset + limit` rows, so the merged page is exact without
    loading the whole history (a large campaign has thousands of email rows).

    Raises:
        PermissionDeniedError: the viewer's role may not view the outbox.
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    campaign = load_visible_campaign(db, viewer, campaign_id, Permission.VIEW_OUTBOX)
    window = offset + limit
    events = [
        *sources.audit_events(db, campaign, group, window),
        *sources.message_events(db, campaign, group, window),
        *sources.reply_events(db, campaign, group, window),
    ]
    backfill = sources.backfill_events(db, campaign, group)
    events = sorted([*events, *backfill], key=lambda event: (event.at, event.id), reverse=True)
    total = (
        sources.audit_count(db, campaign, group)
        + sources.message_count(db, campaign, group)
        + sources.reply_count(db, campaign, group)
        + len(backfill)
    )
    page = events[offset:window]
    return TimelineResponse(
        items=[
            TimelineEntry(
                id=event.id,
                at=event.at,
                group=event.group,
                kind=event.kind,
                title=event.title,
                actor_name=event.actor_name,
                details=event.details,
                backfilled=event.backfilled,
                action=event.kind,
                actor_email=event.actor_email,
                detail=event.title,
            )
            for event in page
        ],
        total=total,
        limit=limit,
        offset=offset,
        has_more=window < total,
    )
