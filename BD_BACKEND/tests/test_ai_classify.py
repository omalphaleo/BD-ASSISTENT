"""Tests for classify_reply: categories, threshold edges, fallbacks, payload privacy and breaker.

Needed because the classifier decides whether a reply stops a sequence (D-093, D-094): a weak
answer must become "unclear", an unusable one "unclassified", and nothing but masked reply text
may reach the provider. Real PostgreSQL for the model setting; the scripted FakeProvider stands
in for the live model, so no test calls a provider.
"""

import json
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.ai import classify
from app.ai.classify import (
    DEFAULT_CLASSIFY_MODEL,
    MODEL_SETTING_KEY,
    SYSTEM_PROMPT,
    classify_reply,
    read_classify_model,
)
from app.ai.classify_schema import ClassifierOutput, ReplyLabel, build_response_schema
from app.ai.fake_classifier import (
    failing_classifier,
    fake_classifier,
    fake_classifier_script,
    garbled_classifier,
)
from app.ai.payloads import contains_contact_details
from app.ai.resilience import DraftCallGuard
from app.config import Settings, get_settings
from app.core.models import Setting
from app.mail.models import ReplyCategory

THRESHOLD = Decimal("0.7")


@pytest.fixture(autouse=True)
def fresh_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test its own breaker so one test's failures never open another's."""
    monkeypatch.setattr(classify, "_classify_guard", DraftCallGuard(max_concurrency=1))


@pytest.fixture
def no_retry_settings() -> Settings:
    """Settings with no retries, so a scripted failure does not wait through backoff."""
    return get_settings().model_copy(update={"ai_max_retries": 0})


def test_reply_label_mirrors_reply_category() -> None:
    """ReplyLabel and mail.models.ReplyCategory have the same values (ai may not import mail)."""
    assert {label.value for label in ReplyLabel} == {c.value for c in ReplyCategory}


def test_confident_answer_keeps_its_category(
    db_session: Session, no_retry_settings: Settings
) -> None:
    """'Sure, send me details' at 0.93 is interested with the model's confidence kept."""
    result = classify_reply(
        db_session,
        "Sure, send me details",
        provider=fake_classifier(ReplyLabel.INTERESTED, 0.93),
        settings=no_retry_settings,
        threshold=THRESHOLD,
    )
    assert result.category is ReplyLabel.INTERESTED
    assert result.confidence == Decimal("0.93")
    assert result.raw_category is ReplyLabel.INTERESTED


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [(0.69, ReplyLabel.UNCLEAR), (0.7, ReplyLabel.NOT_NOW), (0.55, ReplyLabel.UNCLEAR)],
)
def test_threshold_edges(
    db_session: Session, no_retry_settings: Settings, confidence: float, expected: ReplyLabel
) -> None:
    """0.69 is unclear, exactly 0.70 is not; the model's own guess stays in raw_category."""
    result = classify_reply(
        db_session,
        "hmm maybe",
        provider=fake_classifier(ReplyLabel.NOT_NOW, confidence),
        settings=no_retry_settings,
        threshold=THRESHOLD,
    )
    assert result.category is expected
    assert result.raw_category is ReplyLabel.NOT_NOW
    assert result.confidence == Decimal(str(confidence))


def test_threshold_is_the_callers_value(db_session: Session, no_retry_settings: Settings) -> None:
    """A raised threshold of 0.8 turns a 0.75 answer into unclear."""
    result = classify_reply(
        db_session,
        "ok",
        provider=fake_classifier(ReplyLabel.INTERESTED, 0.75),
        settings=no_retry_settings,
        threshold=Decimal("0.8"),
    )
    assert result.category is ReplyLabel.UNCLEAR


@pytest.mark.parametrize(
    "provider_factory", [failing_classifier, garbled_classifier], ids=["unavailable", "garbled"]
)
def test_unusable_answer_is_unclassified(
    db_session: Session, no_retry_settings: Settings, provider_factory
) -> None:  # noqa: ANN001
    """An unavailable provider or invalid JSON gives unclassified, never an exception."""
    result = classify_reply(
        db_session,
        "Thanks",
        provider=provider_factory(),
        settings=no_retry_settings,
        threshold=THRESHOLD,
    )
    assert result.category is ReplyLabel.UNCLASSIFIED
    assert result.confidence is None
    assert result.raw_category is None


@pytest.mark.parametrize(
    "answer",
    [
        {"category": "unclear", "confidence": 0.9},  # the model may not pick an app label
        {"category": "unclassified", "confidence": 0.9},
        {"category": "maybe_later", "confidence": 0.9},
        {"category": "interested", "confidence": 1.4},
        {"category": "interested"},
    ],
)
def test_schema_breaking_answers_are_unclassified(
    db_session: Session, no_retry_settings: Settings, answer: dict[str, object]
) -> None:
    """Out-of-set categories, out-of-range or missing confidence are invalid, so unclassified."""
    result = classify_reply(
        db_session,
        "Thanks",
        provider=fake_classifier_script(answer),
        settings=no_retry_settings,
        threshold=THRESHOLD,
    )
    assert result.category is ReplyLabel.UNCLASSIFIED


def test_blank_reply_is_unclassified_without_calling_the_ai(
    db_session: Session, no_retry_settings: Settings
) -> None:
    """A blank body is not sent to the provider at all."""
    provider = fake_classifier(ReplyLabel.INTERESTED)
    result = classify_reply(
        db_session, "  ", provider=provider, settings=no_retry_settings, threshold=THRESHOLD
    )
    assert result.category is ReplyLabel.UNCLASSIFIED
    assert provider.calls == []


def test_payload_has_no_contact_details_and_text_travels_as_data(
    db_session: Session, no_retry_settings: Settings
) -> None:
    """Email, phone and quoted history never reach the provider; the text is a JSON field."""
    provider = fake_classifier(ReplyLabel.INTERESTED)
    text = (
        "Yes please. Reach me at jo@example.com or +91 98765 43210.\n"
        "On Mon, Sam <sam@example.com> wrote:\n> secret quoted pitch"
    )
    classify_reply(
        db_session, text, provider=provider, settings=no_retry_settings, threshold=THRESHOLD
    )
    call = provider.calls[0]
    assert not contains_contact_details(call.user_content)
    assert "secret quoted pitch" not in call.user_content
    assert set(json.loads(call.user_content)) == {"reply_text"}
    assert call.system_prompt == SYSTEM_PROMPT
    assert call.response_schema == build_response_schema()


def test_open_breaker_fails_fast_to_unclassified(
    db_session: Session, no_retry_settings: Settings
) -> None:
    """After five failures the breaker opens and the next reply is not sent to the provider."""
    broken = failing_classifier()
    for _ in range(5):
        classify_reply(
            db_session, "Hi", provider=broken, settings=no_retry_settings, threshold=THRESHOLD
        )
    healthy = fake_classifier(ReplyLabel.INTERESTED)
    result = classify_reply(
        db_session, "Hi", provider=healthy, settings=no_retry_settings, threshold=THRESHOLD
    )
    assert result.category is ReplyLabel.UNCLASSIFIED
    assert healthy.calls == []


def test_model_setting_falls_back_to_default(db_session: Session) -> None:
    """Missing, blank or non-text rows give the default; a text row is used trimmed."""
    assert read_classify_model(db_session) == DEFAULT_CLASSIFY_MODEL
    db_session.add(Setting(key=MODEL_SETTING_KEY, value="  "))
    db_session.flush()
    assert read_classify_model(db_session) == DEFAULT_CLASSIFY_MODEL
    db_session.query(Setting).filter_by(key=MODEL_SETTING_KEY).update({"value": " my-model "})
    assert read_classify_model(db_session) == "my-model"


def test_model_setting_is_sent_to_the_provider(
    db_session: Session, no_retry_settings: Settings
) -> None:
    """The model named in the setting is the one the provider is asked to use."""
    db_session.add(Setting(key=MODEL_SETTING_KEY, value="custom-model"))
    db_session.flush()
    provider = fake_classifier(ReplyLabel.INTERESTED)
    classify_reply(
        db_session, "Hi", provider=provider, settings=no_retry_settings, threshold=THRESHOLD
    )
    assert provider.calls[0].model == "custom-model"


def test_output_model_rejects_app_labels() -> None:
    """ClassifierOutput itself refuses unclear and unclassified."""
    with pytest.raises(ValueError):
        ClassifierOutput(category=ReplyLabel.UNCLEAR, confidence=0.5)
