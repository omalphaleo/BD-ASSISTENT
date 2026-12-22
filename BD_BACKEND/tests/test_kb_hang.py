"""Tests that a knowledge run can no longer wait without limit (T-668).

Needed because a run once sat for 26 minutes inside one AI step with no note: every request must
end within 60 seconds, a long wait asked by Groq must schedule a later run instead of sleeping,
and the 10-minute slice must also cover waiting. A fake clock stands in for time and fakes stand
in for Groq and the queue; nothing sleeps and nothing calls the network.
"""

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_kb_pacing_resume import SENTENCES, _pinned, _sections
from test_kb_pipeline import RuleProvider, _text_source

from app.ai import groq, knowledge_tasks
from app.ai.adapter import AiUnavailableError, TransientProviderError
from app.ai.knowledge_pacing import AiBusyError, AiPacer
from app.ai.knowledge_pipeline import (
    ANALYSIS_SLICE_SECONDS,
    CLOSING_SECONDS,
    DAILY_LIMIT_NOTE,
    PAUSED_NOTE,
    PipelineOutcome,
    SourcePausedError,
    process_source,
)
from app.config import get_settings
from app.content.models import KnowledgeCandidate, KnowledgeSource, KnowledgeSourceStatus
from app.imports.storage import LocalDiskStorage


class _Clock:
    """A fake monotonic clock; sleeping only moves it forward."""

    def __init__(self) -> None:
        self.time = 0.0
        self.waits: list[float] = []

    def monotonic(self) -> float:
        """The fake time."""
        return self.time

    def sleep(self, seconds: float) -> None:
        """Move the fake time forward and remember the wait."""
        self.waits.append(seconds)
        self.time += seconds


@pytest.fixture
def storage(tmp_path: Path) -> LocalDiskStorage:
    """A temporary folder standing in for UPLOAD_DIR/knowledge."""
    return LocalDiskStorage(tmp_path / "knowledge")


def _process(
    db: Session,
    source: KnowledgeSource,
    provider: RuleProvider,
    storage: LocalDiskStorage,
    clock: _Clock,
) -> PipelineOutcome:
    """One pipeline run on the fake clock, judging after every chunk."""
    return process_source(
        db,
        source.id,
        provider=provider,
        settings=get_settings().model_copy(update=_pinned(knowledge_judge_batch_size=1)),
        storage=storage,
        sleep=clock.sleep,
        pacer=AiPacer(7, monotonic=clock.monotonic, sleep=clock.sleep),
        monotonic=clock.monotonic,
    )


# --- Point 1: a total limit per request -----------------------------------------------------


def test_a_request_that_never_answers_is_given_up_and_the_client_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the deadline reached, a blocked request becomes a transient error."""
    assert groq.MAX_REQUEST_SECONDS == 60
    release = threading.Event()
    closed: list[bool] = []

    class _HangingGroq:
        """Stands in for the SDK client: the request blocks until the test releases it."""

        def __init__(self, **_kwargs: Any) -> None:
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        def _create(self, **_kwargs: Any) -> None:
            release.wait()

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(groq, "Groq", _HangingGroq)
    monkeypatch.setattr(groq, "MAX_REQUEST_SECONDS", 0)  # the deadline is already over

    with pytest.raises(TransientProviderError, match="RequestDeadlineExceeded"):
        groq.GroqProvider(api_key="test").generate(
            model="m",
            system_prompt="s",
            user_content="u",
            response_schema={},
            timeout_seconds=30,
        )
    release.set()

    assert closed == [True]


# --- Points 2 and 3: long waits and the daily limit -----------------------------------------


@pytest.mark.parametrize(
    ("message", "seconds", "daily"),
    [
        ("Please try again in 500ms.", 0.5, False),
        ("tokens per day (TPD): Limit 200000. Please try again in 1h2m3s.", 3723, True),
        ("requests per minute (RPM). Please try again in 7m12.5s.", 432.5, False),
    ],
)
def test_groq_waits_and_daily_limits_are_read_correctly(
    message: str, seconds: float, daily: bool
) -> None:
    """Milliseconds are not minutes, hours are understood, "per day" is a daily limit."""
    error: Any = SimpleNamespace(response=SimpleNamespace(headers={}), message=message)

    assert groq.retry_after_hint(error) == pytest.approx(seconds)
    assert groq.is_daily_limit(error) is daily


def test_a_wait_over_60_seconds_is_not_slept_and_saved_work_is_kept(
    db_session: Session, storage: LocalDiskStorage
) -> None:
    """A daily-limit 429 after two chunks: paused at once with the wait, two results saved."""
    source = _text_source(db_session, _sections(SENTENCES))
    proofs = {name: [text] for name, text in SENTENCES.items()}
    clock = _Clock()

    class _DailyLimit(RuleProvider):
        """Answers four calls, then reports the daily limit."""

        def generate(self, **kwargs: Any) -> Any:
            if len(self.calls) >= 4:
                raise TransientProviderError("429", retry_after_seconds=900, daily_limit=True)
            return super().generate(**kwargs)

    with pytest.raises(SourcePausedError) as caught:
        _process(db_session, source, _DailyLimit(proofs), storage, clock)

    assert (caught.value.retry_after_seconds, caught.value.daily_limit) == (900, True)
    assert max(clock.waits) <= 7  # only the pacing gap
    assert db_session.scalar(select(func.count()).select_from(KnowledgeCandidate)) == 2


def test_the_pacer_raises_on_a_long_wait_without_sleeping() -> None:
    """One attempt, no sleep, and the hint is passed on."""
    clock = _Clock()
    pacer = AiPacer(7, monotonic=clock.monotonic, sleep=clock.sleep)

    def attempt() -> None:
        """What generate_structured raises when Groq asks for a ten-minute wait."""
        error = AiUnavailableError("busy")
        error.__cause__ = TransientProviderError("429", retry_after_seconds=600)
        raise error

    with pytest.raises(AiBusyError) as caught:
        pacer.call(attempt)

    assert caught.value.retry_after_seconds == 600
    assert clock.waits == []


@pytest.mark.parametrize(
    ("paused", "continuation", "note", "next_count", "delay"),
    [
        (SourcePausedError(900, daily_limit=True), 30, DAILY_LIMIT_NOTE, 30, 901),
        (SourcePausedError(90), 30, PAUSED_NOTE, 30, 120),
        (SourcePausedError(), 4, PAUSED_NOTE, 5, 120),
    ],
)
def test_the_next_run_is_scheduled_when_groq_allows_and_long_waits_are_not_counted(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    paused: SourcePausedError,
    continuation: int,
    note: str,
    next_count: int,
    delay: int,
) -> None:
    """Note, delay (at least 120 s) and continuation count for each kind of pause."""
    source = _text_source(db_session, _sections(SENTENCES))
    scheduled: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        knowledge_tasks, "_schedule_continuation", lambda *args: scheduled.append(args)
    )

    knowledge_tasks._pause(db_session, source.id, paused, continuation, 0)

    assert scheduled == [(source.id, next_count, 0, delay)]
    assert source.note == note
    assert source.status is KnowledgeSourceStatus.EXTRACTING


# --- Point 4: the slice also covers waiting -------------------------------------------------


@pytest.mark.parametrize(("call_seconds", "hint"), [(1.0, 50.0), (58.0, None)])
def test_a_run_ends_within_twelve_minutes(
    db_session: Session,
    storage: LocalDiskStorage,
    call_seconds: float,
    hint: float | None,
) -> None:
    """Repeated 429 waits, or very slow answers: the run pauses before 12 minutes."""
    sentences = {f"Company{n}": f"Company{n} Ltd cut time by {n + 20}%." for n in range(20)}
    source = _text_source(db_session, _sections(sentences))
    clock = _Clock()

    class _Slow(RuleProvider):
        """Each call takes `call_seconds`; with a hint, every other call is a 429."""

        attempts = 0

        def generate(self, **kwargs: Any) -> Any:
            self.attempts += 1
            clock.time += call_seconds
            if hint is not None and self.attempts % 2:
                raise TransientProviderError("429", retry_after_seconds=hint)
            return super().generate(**kwargs)

    with pytest.raises(SourcePausedError):
        _process(db_session, source, _Slow(), storage, clock)

    assert ANALYSIS_SLICE_SECONDS + CLOSING_SECONDS + 60 == 720
    assert clock.time <= 720


# --- Point 5: the progress note -------------------------------------------------------------


def test_the_note_is_saved_at_the_start_and_after_every_chunk(
    db_session: Session, storage: LocalDiskStorage
) -> None:
    """The note seen at each extraction counts the chunks already done."""
    source = _text_source(db_session, _sections(SENTENCES))
    seen: list[str | None] = []

    class _Watching(RuleProvider):
        """Records the source note at every call."""

        def generate(self, **kwargs: Any) -> Any:
            seen.append(source.note)
            return super().generate(**kwargs)

    _process(db_session, source, _Watching(), storage, _Clock())

    assert seen == [f"Writing proof points: {done} of 5 chunks done." for done in range(5)]
