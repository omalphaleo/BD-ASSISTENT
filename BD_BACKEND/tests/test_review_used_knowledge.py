"""Tests for the used knowledge items on the review response (T-618).

Needed because the reviewer must be able to see which approved items a draft actually used, with
each item's title and the name of the source it was approved from. The field is additive: a
sequence that used nothing returns an empty list, so existing clients keep working. Fake data
only; the review service is called directly with the campaign owner as the actor.
"""

from factories.campaigns import make_reviewable_sequence
from factories.content import make_knowledge_item
from factories.core import make_user
from factories.knowledge_sources import make_candidate, make_source
from sqlalchemy.orm import Session

from app.campaigns.review import get_sequence
from app.content.models import KnowledgeItemStatus
from app.core.clock import now


def _item(db: Session, title: str) -> object:
    """An approved knowledge item with the given title."""
    return make_knowledge_item(
        db, title=title, status=KnowledgeItemStatus.APPROVED, approved_at=now()
    )


def test_a_sequence_that_used_nothing_returns_an_empty_list(db_session: Session) -> None:
    """No used items recorded: the new field is an empty list, the rest is unchanged."""
    owner = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=owner)

    detail = get_sequence(db_session, owner, sequence.id)

    assert detail.used_knowledge_items == []
    assert detail.guidance is not None


def test_used_items_come_back_with_title_and_source_name(db_session: Session) -> None:
    """A used item approved from a source shows its title and that source's name."""
    owner = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=owner)
    source = make_source(db_session, name="Case studies 2026")
    from_source = _item(db_session, "Cut onboarding time")
    make_candidate(db_session, source=source, knowledge_item_id=from_source.id)
    by_hand = _item(db_session, "Typed in by an admin")
    sequence.used_knowledge_item_ids = [str(from_source.id), str(by_hand.id)]
    db_session.flush()

    detail = get_sequence(db_session, owner, sequence.id)

    assert [(u.title, u.source_name) for u in detail.used_knowledge_items] == [
        ("Cut onboarding time", "Case studies 2026"),
        ("Typed in by an admin", None),
    ]
    assert detail.used_knowledge_items[0].id == from_source.id


def test_a_used_item_that_no_longer_exists_is_skipped(db_session: Session) -> None:
    """An id whose item was deleted since the draft is left out instead of failing the page."""
    owner = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=owner)
    kept = _item(db_session, "Still here")
    sequence.used_knowledge_item_ids = [
        "6f1c1b0e-0000-4000-8000-000000000000",
        str(kept.id),
    ]
    db_session.flush()

    detail = get_sequence(db_session, owner, sequence.id)

    assert [u.title for u in detail.used_knowledge_items] == ["Still here"]
