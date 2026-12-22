"""Tests for the knowledge probe tool (T-618): the report an operator reads to tune the threshold.

Needed because the tool is how the similarity threshold gets tuned on real data: it must list
every candidate with its role and score, mark exactly the items drafting would supply, say so when
the embedder is down, refuse an unknown lead or a lead outside the given campaign, and print no
contact detail. The embedder is fake and vectors are pinned; nothing is written.
"""

import math
import uuid

import pytest
from factories.campaigns import make_campaign, make_campaign_lead
from factories.content import make_knowledge_embedding, make_knowledge_item
from factories.leads import make_company, make_person
from sqlalchemy.orm import Session

from app.ai.fake import FakeEmbeddingProvider, timeout_error
from app.ai.knowledge_probe import ProbeError, build_report
from app.config import get_settings
from app.content.knowledge import DEFAULT_EMBEDDING_MODEL
from app.content.models import EMBEDDING_DIMENSION, KnowledgeItemStatus, KnowledgeItemType
from app.content.seed_defaults import seed_defaults
from app.core.clock import now


def _vector(similarity: float) -> list[float]:
    """A unit vector with the given cosine similarity to the axis-0 query vector."""
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[0] = similarity
    vector[1] = math.sqrt(1 - similarity**2)
    return vector


def _item(db: Session, title: str, similarity: float, item_type: KnowledgeItemType) -> None:
    """An approved, embedded item at the given similarity to the query."""
    item = make_knowledge_item(
        db, title=title, type=item_type, status=KnowledgeItemStatus.APPROVED, approved_at=now()
    )
    make_knowledge_embedding(
        db, item=item, embedding=_vector(similarity), model_name=DEFAULT_EMBEDDING_MODEL
    )


def _lead(db: Session) -> uuid.UUID:
    """A lead with a company, returning the person id."""
    company = make_company(db, industry="Software", employee_count=120)
    return make_person(db, company_id=company.id, first_name="Ada", title="CTO").id


def _line(report: str, title: str) -> str:
    """The report line of the item with this title."""
    return next(line for line in report.splitlines() if line.endswith(title))


def test_the_report_lists_every_candidate_and_marks_the_supplied_ones(db_session: Session) -> None:
    """A fitting case study and offering are SUPPLIED; a distant one is listed as left out."""
    seed_defaults(db_session)
    _item(db_session, "Proof that fits", 0.9, KnowledgeItemType.CASE_STUDY)
    _item(db_session, "Offering that fits", 0.7, KnowledgeItemType.SOLUTION)
    _item(db_session, "Far away offering", 0.1, KnowledgeItemType.SOLUTION)
    provider = FakeEmbeddingProvider(default_vector=_vector(1.0))

    report = build_report(db_session, _lead(db_session), get_settings(), provider=provider)

    assert _line(report, "Proof that fits").startswith("SUPPLIED")
    assert " proof " in _line(report, "Proof that fits")
    assert "0.9000" in _line(report, "Proof that fits")
    assert _line(report, "Offering that fits").startswith("SUPPLIED")
    assert _line(report, "Far away offering").startswith("left out")
    assert "candidates: 3; supplied: 2" in report


def test_the_report_shows_the_query_text_but_no_name_or_contact(db_session: Session) -> None:
    """Only industry, size band, title and technologies appear; never the first name."""
    seed_defaults(db_session)
    provider = FakeEmbeddingProvider(default_vector=_vector(1.0))

    report = build_report(db_session, _lead(db_session), get_settings(), provider=provider)

    assert "CTO" in report
    assert "Ada" not in report
    assert "@" not in report


def test_a_down_embedder_is_reported_and_nothing_is_supplied(db_session: Session) -> None:
    """The report says the embedding failed and lists no candidate as supplied."""
    seed_defaults(db_session)
    _item(db_session, "Any item", 0.9, KnowledgeItemType.SOLUTION)
    provider = FakeEmbeddingProvider(failures=[timeout_error()] * 10)

    report = build_report(db_session, _lead(db_session), get_settings(), provider=provider)

    assert "nothing is supplied" in report
    assert "SUPPLIED" not in report


def test_an_unknown_lead_is_refused(db_session: Session) -> None:
    """A random id raises a readable ProbeError."""
    with pytest.raises(ProbeError, match="no such lead"):
        build_report(db_session, uuid.uuid4(), get_settings(), provider=FakeEmbeddingProvider())


def test_a_lead_outside_the_given_campaign_is_refused(db_session: Session) -> None:
    """With --campaign-id the lead must be in that campaign; a member passes."""
    seed_defaults(db_session)
    campaign = make_campaign(db_session)
    member = make_person(db_session)
    make_campaign_lead(db_session, campaign=campaign, person=member)
    provider = FakeEmbeddingProvider(default_vector=_vector(1.0))

    with pytest.raises(ProbeError, match="not in that campaign"):
        build_report(
            db_session, _lead(db_session), get_settings(), campaign.id, provider=provider
        )
    assert "candidates: 0" in build_report(
        db_session, member.id, get_settings(), campaign.id, provider=provider
    )
