"""Whose campaigns a user may look at: their own, plus reps they were granted read-only (T-220).

Needed because the rule "a rep sees only their own work" now has one exception: an admin-granted
view link (rep_view_access) lets one rep read another rep's campaigns, drafts and outbox. The
campaign, review and outbox services call these helpers so the rule lives in one place. A view
link never grants editing: every write still goes through `require_owner`.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import RepViewAccess, User, UserRole


def viewable_owner_ids(actor: User) -> frozenset[uuid.UUID]:
    """The owners whose campaigns a REP may read: themselves and every rep granted to them.

    Managers and admins see everything through their role, so they are not handled here. The
    session is taken from the user object (it always comes from a request session); a user with
    no session simply gets their own id.
    """
    owner_ids = {actor.id}
    session = Session.object_session(actor)
    if session is not None and actor.role is UserRole.REP:
        granted = select(RepViewAccess.target_id).where(RepViewAccess.viewer_id == actor.id)
        owner_ids.update(session.scalars(granted))
    return frozenset(owner_ids)
