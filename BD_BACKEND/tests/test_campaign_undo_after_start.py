"""Tests of the undo rule once a campaign has started sending (M5-A4, decision 2).

Needed because `campaigns` may not look at the outreach queue, so approval can be undone only
while the campaign is still approved: once it is running, paused or completed the undo is refused
(and answered 409 by the route), so no queued message is ever orphaned. Data is synthetic.
"""

import pytest
from factories.campaigns import make_campaign, make_reviewable_sequence
from factories.core import make_user
from sqlalchemy.orm import Session

from app.campaigns import review
from app.campaigns.models import CampaignStatus, SequenceStatus
from app.campaigns.review import UndoAfterStartError


def _approved_sequence(db: Session, status: CampaignStatus):
    """An approved sequence in a campaign with the given status, and the owning rep."""
    owner = make_user(db)
    campaign = make_campaign(db, owner=owner, status=status)
    sequence = make_reviewable_sequence(db, campaign=campaign, status=SequenceStatus.APPROVED)
    return sequence, owner, campaign


def test_undo_still_works_while_the_campaign_is_approved(db_session: Session) -> None:
    """Before start, undo returns the sequence to ready and the campaign to review."""
    sequence, owner, campaign = _approved_sequence(db_session, CampaignStatus.APPROVED)
    review.undo_approval(db_session, owner, sequence.id)
    db_session.refresh(sequence)
    db_session.refresh(campaign)
    assert sequence.status is SequenceStatus.READY
    assert campaign.status is CampaignStatus.AWAITING_REVIEW


@pytest.mark.parametrize(
    "status", [CampaignStatus.RUNNING, CampaignStatus.PAUSED, CampaignStatus.COMPLETED]
)
def test_undo_is_refused_once_the_campaign_has_started(
    db_session: Session, status: CampaignStatus
) -> None:
    """Running, paused or completed: undo raises and the sequence stays approved."""
    sequence, owner, campaign = _approved_sequence(db_session, status)
    with pytest.raises(UndoAfterStartError):
        review.undo_approval(db_session, owner, sequence.id)
    db_session.refresh(sequence)
    db_session.refresh(campaign)
    assert (sequence.status, campaign.status) == (SequenceStatus.APPROVED, status)
