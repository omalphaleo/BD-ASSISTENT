"""Tests of reply triage on a real PostgreSQL with a fake AI provider (M6-A5).

Needed because triage is where the safety order of the pipeline is decided: a bounce notice and an
unsubscribe request are handled by fixed rules without ever calling the AI (D-080, D-096), a
low-confidence answer becomes "unclear" and a missing or failing AI becomes "unclassified"
(D-094), and a retried job must not classify twice. Data is synthetic; no model is called.
"""

from decimal import Decimal

import pytest
from factories.mail import make_inbound_message, make_outbox_message, make_sent_sequence
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.fake import FakeProvider
from app.ai.fake_classifier import failing_classifier, fake_classifier
from app.config import Settings, get_settings
from app.mail.models import (
    BounceKind,
    BounceRecord,
    ClassificationMethod,
    InboundMessage,
    ReplyCategory,
    ReplyClassification,
)
from app.mail.triage import triage_inbound

SENT_ID = "<sent-1@us.example>"


@pytest.fixture
def settings() -> Settings:
    """Settings with no AI retries, so a scripted failure does not wait through backoff."""
    return get_settings().model_copy(update={"ai_max_retries": 0})


def _reply(db: Session, body: str, **overrides: object) -> InboundMessage:
    """A stored reply on a fresh thread with the given text."""
    sequence = make_sent_sequence(db)
    return make_inbound_message(db, thread=sequence.thread, body_text=body, **overrides)


def _bounce_notice(db: Session, body_tail: str = "") -> InboundMessage:
    """A stored delivery-failure notice naming a sent email (its Outbox copy is SENT_ID)."""
    sequence = make_sent_sequence(db)
    make_outbox_message(db, message=sequence.messages[0], internet_message_id=SENT_ID)
    return make_inbound_message(
        db,
        thread=sequence.thread,
        from_address="mailer-daemon@mx.example",
        subject="Undeliverable: hello",
        body_text=f"Status: 5.1.1\nMessage-ID: {SENT_ID}\n{body_tail}",
        in_reply_to=SENT_ID,
    )


def _classification_count(db: Session) -> int:
    """How many classification rows exist."""
    return db.scalar(select(func.count()).select_from(ReplyClassification)) or 0


def test_unsubscribe_text_is_a_rule_result_and_never_calls_the_ai(
    db_session: Session, settings: Settings
) -> None:
    """ "Please remove me" is `unsubscribe` by rule, with no confidence, and the AI is untouched."""
    provider = fake_classifier("interested")
    inbound = _reply(db_session, "Please remove me from your list.")
    result = triage_inbound(db_session, inbound, provider=provider, settings=settings)
    assert result.classification is not None
    assert result.classification.category is ReplyCategory.UNSUBSCRIBE
    assert result.classification.method is ClassificationMethod.RULE
    assert result.classification.confidence is None
    assert provider.calls == []


def test_unsubscribe_rule_works_with_the_ai_unavailable(
    db_session: Session, settings: Settings
) -> None:
    """With no provider at all the unsubscribe rule still decides (FR5: rules never need the AI)."""
    inbound = _reply(db_session, "Unsubscribe me please")
    result = triage_inbound(db_session, inbound, provider=None, settings=settings)
    assert result.classification is not None
    assert result.classification.category is ReplyCategory.UNSUBSCRIBE


def test_bounce_notice_is_recorded_without_a_classification(
    db_session: Session, settings: Settings
) -> None:
    """A permanent bounce writes a BounceRecord only: no category, no AI call (decision 5)."""
    provider = fake_classifier("interested")
    result = triage_inbound(
        db_session, _bounce_notice(db_session), provider=provider, settings=settings
    )
    assert result.classification is None
    assert result.bounce is not None and result.bounce.kind is BounceKind.PERMANENT
    assert _classification_count(db_session) == 0
    assert provider.calls == []


def test_bounce_quoting_an_unsubscribe_request_is_still_a_bounce(
    db_session: Session, settings: Settings
) -> None:
    """A bounce whose body says "unsubscribe me" is a bounce, never an opt-out of the daemon."""
    inbound = _bounce_notice(db_session, "To stop emails reply unsubscribe me")
    result = triage_inbound(db_session, inbound, provider=None, settings=settings)
    assert result.bounce is not None and result.classification is None


def test_confident_ai_answer_is_stored_with_confidence_and_model(
    db_session: Session, settings: Settings
) -> None:
    """A 0.93 "interested" answer is stored as method ai with its confidence and model name."""
    inbound = _reply(db_session, "Sure, send me details.")
    result = triage_inbound(
        db_session, inbound, provider=fake_classifier("interested", 0.93), settings=settings
    )
    classification = result.classification
    assert classification is not None
    assert classification.category is ReplyCategory.INTERESTED
    assert classification.method is ClassificationMethod.AI
    assert classification.confidence == Decimal("0.93")
    assert classification.model_name


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [(0.69, ReplyCategory.UNCLEAR), (0.70, ReplyCategory.NOT_NOW)],
)
def test_threshold_edge_uses_the_default_setting(
    db_session: Session, settings: Settings, confidence: float, expected: ReplyCategory
) -> None:
    """0.69 is below the default 0.7 threshold ("unclear"); 0.70 itself passes."""
    inbound = _reply(db_session, "maybe later")
    result = triage_inbound(
        db_session, inbound, provider=fake_classifier("not_now", confidence), settings=settings
    )
    assert result.classification is not None
    assert result.classification.category is expected


def test_no_provider_is_unclassified(db_session: Session, settings: Settings) -> None:
    """A provider that could not be built (None) gives "unclassified", not an error."""
    inbound = _reply(db_session, "Interesting, tell me more.")
    result = triage_inbound(db_session, inbound, provider=None, settings=settings)
    assert result.classification is not None
    assert result.classification.category is ReplyCategory.UNCLASSIFIED
    assert result.classification.confidence is None and result.classification.model_name is None


def test_failing_ai_is_unclassified(db_session: Session, settings: Settings) -> None:
    """A provider that fails is "unclassified" and the reply is still stored for the rep."""
    inbound = _reply(db_session, "Interesting, tell me more.")
    result = triage_inbound(
        db_session, inbound, provider=failing_classifier(permanent=True), settings=settings
    )
    assert result.classification is not None
    assert result.classification.category is ReplyCategory.UNCLASSIFIED


def test_second_triage_returns_the_stored_result_without_calling_the_ai(
    db_session: Session, settings: Settings
) -> None:
    """A retried job gets the same row back, adds none and does not ask the model again."""
    inbound = _reply(db_session, "Sure, send me details.")
    first = triage_inbound(
        db_session, inbound, provider=fake_classifier("interested"), settings=settings
    )
    provider = FakeProvider([])
    second = triage_inbound(db_session, inbound, provider=provider, settings=settings)
    assert first.classification is not None and second.classification is not None
    assert second.classification.id == first.classification.id
    assert provider.calls == []
    assert _classification_count(db_session) == 1


def test_second_bounce_triage_adds_no_second_record(
    db_session: Session, settings: Settings
) -> None:
    """Triaging the same bounce twice keeps one BounceRecord."""
    inbound = _bounce_notice(db_session)
    first = triage_inbound(db_session, inbound, provider=None, settings=settings)
    second = triage_inbound(db_session, inbound, provider=None, settings=settings)
    assert first.bounce is not None and second.bounce is not None
    assert first.bounce.id == second.bounce.id
    assert db_session.scalar(select(func.count()).select_from(BounceRecord)) == 1
