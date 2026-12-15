"""Scripted classifier answers for tests, built on the existing FakeProvider.

Needed because tests must never call a live model (CLAUDE.md) and M6 tests across mail triage,
the poller and the simulate screen all need a classifier that answers a chosen category and
confidence, fails, or answers badly. They use these helpers instead of writing JSON by hand.
"""

from app.ai.adapter import PermanentProviderError, TransientProviderError
from app.ai.classify_schema import ReplyLabel
from app.ai.fake import FakeProvider, Outcome


def classifier_answer(category: ReplyLabel | str, confidence: float) -> dict[str, object]:
    """One well-formed model answer for the classifier."""
    return {"category": str(category), "confidence": confidence}


def fake_classifier(category: ReplyLabel | str, confidence: float = 0.95) -> FakeProvider:
    """A provider that always answers `category` with `confidence`."""
    return FakeProvider([classifier_answer(category, confidence)])


def fake_classifier_script(*outcomes: Outcome) -> FakeProvider:
    """A provider that plays the given outcomes in order: answers, raw strings or exceptions."""
    return FakeProvider(list(outcomes))


def failing_classifier(*, permanent: bool = False) -> FakeProvider:
    """A provider that always fails: a timeout (retried by the adapter), or a rejection."""
    error: Exception = (
        PermanentProviderError("rejected") if permanent else TransientProviderError("timeout")
    )
    return FakeProvider([error])


def garbled_classifier() -> FakeProvider:
    """A provider whose answer is not valid JSON, so the result must be "unclassified"."""
    return FakeProvider(["this is not json"])
