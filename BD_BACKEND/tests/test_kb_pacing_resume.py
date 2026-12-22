"""Tests for the knowledge pipeline's AI pacing, rate-limit retries and resume (T-623).

Needed because Groq allows about 10 requests a minute: the pipeline must space its calls, wait
and retry on a 429, save every batch of results as it goes, and when the AI stays busy pause
the source (never fail it) so the next run continues from the saved progress without writing a
candidate twice. Fakes stand in for Groq, the clock and sleep; nothing waits and nothing calls
the network. The knowledge settings are pinned to the code's defaults, so a developer's `.env`
cannot change the results.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_kb_pipeline import RuleProvider, _candidates, _no_sleep, _run, _text_source

from app.ai.adapter import AiInvalidOutputError, AiUnavailableError, TransientProviderError
from app.ai.groq import retry_after_hint
from app.ai.knowledge_pacing import MAX_RETRIES, AiBusyError, AiPacer, retry_wait_seconds
from app.ai.knowledge_pipeline import (
    PAUSED_NOTE,
    PipelineOutcome,
    SourcePausedError,
    mark_source_paused,
    process_source,
)
from app.config import Settings, get_settings
from app.content.knowledge_chunking import TARGET_MIN_CHARS
from app.content.knowledge_filters import chunk_priority
from app.content.models import KnowledgeCandidate, KnowledgeChunk, KnowledgeSourceStatus
from app.imports.storage import LocalDiskStorage

# Every knowledge setting at its default in code, whatever the developer's environment says.
DEFAULT_KNOWLEDGE_SETTINGS: dict[str, Any] = {
    name: field.default
    for name, field in Settings.model_fields.items()
    if name.startswith("knowledge_")
}


def _pinned(**overrides: object) -> dict[str, Any]:
    """The default knowledge settings with some values changed for one test."""
    return {**DEFAULT_KNOWLEDGE_SETTINGS, **overrides}


# --- The pacer ------------------------------------------------------------------------------


class _Clock:
    """A fake monotonic clock whose sleep simply moves time forward (and records the waits)."""

    def __init__(self) -> None:
        self.time = 100.0
        self.waits: list[float] = []

    def monotonic(self) -> float:
        """The fake time."""
        return self.time

    def sleep(self, seconds: float) -> None:
        """Move the fake time forward and remember the wait."""
        self.waits.append(seconds)
        self.time += seconds


def _busy(hint: float | None = None) -> AiUnavailableError:
    """What generate_structured raises (max_retries=0) for a 429: AiUnavailableError from a
    TransientProviderError."""
    error = AiUnavailableError("the AI provider did not answer in time")
    error.__cause__ = TransientProviderError("429", retry_after_seconds=hint)
    return error


def test_the_gap_counts_from_the_start_of_the_previous_call() -> None:
    """A call that took 2 s of a 7 s gap leaves 5 s to wait, not 7."""
    clock = _Clock()
    pacer = AiPacer(7, monotonic=clock.monotonic, sleep=clock.sleep)

    def slow_call() -> str:
        clock.time += 2
        return "ok"

    assert pacer.call(slow_call) == "ok"
    assert pacer.call(lambda: "ok") == "ok"

    assert clock.waits == [5]


def test_a_rate_limit_waits_the_hint_plus_one_second_and_retries_the_same_call() -> None:
    """A 429 saying "try again in 6s" waits 7 s, then the same call succeeds."""
    clock = _Clock()
    pacer = AiPacer(1, monotonic=clock.monotonic, sleep=clock.sleep)
    outcomes: list[Any] = [_busy(6), "answer"]

    def attempt() -> str:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    assert pacer.call(attempt) == "answer"
    assert 7 in clock.waits and outcomes == []


def test_without_a_hint_the_waits_are_5_10_20_40_60_and_then_the_call_is_given_up() -> None:
    """Five retries with the fixed waits; the sixth failure raises AiBusyError."""
    clock = _Clock()
    pacer = AiPacer(1, monotonic=clock.monotonic, sleep=clock.sleep)
    attempts = 0

    def always_busy() -> str:
        nonlocal attempts
        attempts += 1
        raise _busy()

    with pytest.raises(AiBusyError):
        pacer.call(always_busy)

    assert attempts == MAX_RETRIES + 1
    assert [wait for wait in clock.waits if wait >= 5] == [5, 10, 20, 40, 60]


def test_a_permanent_or_invalid_answer_is_not_retried() -> None:
    """A bad key (permanent) and a bad answer format fail at once with their own error."""
    pacer = AiPacer(1, monotonic=_Clock().monotonic, sleep=_no_sleep)
    calls = 0

    def permanent() -> str:
        nonlocal calls
        calls += 1
        raise AiUnavailableError("the AI provider rejected the request")

    def invalid() -> str:
        raise AiInvalidOutputError("bad format")

    with pytest.raises(AiUnavailableError) as caught:
        pacer.call(permanent)
    assert not isinstance(caught.value, AiBusyError) and calls == 1
    with pytest.raises(AiInvalidOutputError):
        pacer.call(invalid)


def test_retry_wait_uses_the_hint_or_the_fixed_schedule() -> None:
    """Hint plus 1 s; else the schedule, staying on 60 s after the last step."""
    assert retry_wait_seconds(TransientProviderError("x", retry_after_seconds=2.5), 1) == 3.5
    assert [retry_wait_seconds(TransientProviderError("x"), n) for n in (1, 2, 3, 4, 5, 6)] == [
        5,
        10,
        20,
        40,
        60,
        60,
    ]


def test_groq_hint_is_read_from_the_header_or_the_message() -> None:
    """retry-after header wins; else "try again in 6.2s" and "1m6s" are understood."""
    def error(headers: dict[str, str], message: str) -> Any:
        return SimpleNamespace(response=SimpleNamespace(headers=headers), message=message)

    assert retry_after_hint(error({"retry-after": "4"}, "")) == 4
    assert retry_after_hint(error({}, "Limit 10. Please try again in 6.2s.")) == 6.2
    assert retry_after_hint(error({}, "try again in 1m6s")) == 66
    assert retry_after_hint(error({}, "something else")) is None


def test_the_gap_setting_defaults_to_7_and_cannot_go_below_1() -> None:
    """KNOWLEDGE_AI_MIN_GAP_SECONDS: default 7; 0.5 is refused."""
    assert DEFAULT_KNOWLEDGE_SETTINGS["knowledge_ai_min_gap_seconds"] == 7
    settings = get_settings()
    with pytest.raises(ValidationError):
        Settings.model_validate({**settings.model_dump(), "knowledge_ai_min_gap_seconds": 0.5})


def test_chunks_from_proof_pages_and_with_figures_come_first() -> None:
    """Case-study style URLs score highest, then figures, then outcome words, then the rest."""
    page = "https://example.com/case-studies/acme"
    plain = "We are a friendly company."
    figure = "The project cut costs by 40%."
    assert chunk_priority(plain, page) > chunk_priority(figure, "https://example.com/about")
    assert chunk_priority(figure, None) > chunk_priority(plain, None)
    assert chunk_priority("We reduced waiting time.", None) > chunk_priority(plain, None)
    for hint in ("customer", "success", "client"):
        assert chunk_priority(plain, f"https://example.com/{hint}s/x") == 4


# --- Saved progress and resume --------------------------------------------------------------

SENTENCES = {
    "Alpha": "Alpha Corp cut reporting time by 41% for 1,200 users.",
    "Beta": "Beta Inc grew online revenue by 23% in 9 months.",
    "Gamma": "Gamma Ltd saved 15 hours a week across 80 staff.",
    "Delta": "Delta GmbH won the 2022 Regional Quality Award.",
    "Epsilon": "Epsilon SA moved 5 warehouses to one platform in 6 weeks.",
}
# Long enough that each section reaches TARGET_MIN_CHARS: the chunker merges shorter neighbours,
# and these tests need exactly one chunk per sentence.
FILLER = " The team documented every step of the delivery for the client." * 10
assert len(FILLER) >= TARGET_MIN_CHARS


def _sections(sentences: dict[str, str]) -> str:
    """One long, proof-worthy section per sentence, far enough apart to be separate chunks."""
    return "\n\n".join(f"# {name}\n\n{text}{FILLER}" for name, text in sentences.items())


class _FlakyProvider(RuleProvider):
    """Answers like RuleProvider for `ok_calls` calls, then fails every call with a 429."""

    def __init__(self, ok_calls: int, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.ok_calls = ok_calls

    def generate(self, **kwargs: Any) -> Any:
        """A rate-limit error once the allowance is used up; otherwise the rule answer."""
        if len(self.calls) >= self.ok_calls:
            self.calls.append({"system": kwargs["system_prompt"], "user": kwargs["user_content"]})
            raise TransientProviderError("429", retry_after_seconds=1)
        return super().generate(**kwargs)


@pytest.fixture
def storage(tmp_path: Path) -> LocalDiskStorage:
    """A temporary folder standing in for UPLOAD_DIR/knowledge."""
    return LocalDiskStorage(tmp_path / "knowledge")


def _count(db: Session, model: type) -> int:
    """How many rows a table has."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def test_a_busy_ai_pauses_the_source_and_the_next_run_continues_without_duplicates(
    db_session: Session, storage: LocalDiskStorage
) -> None:
    """429s after 4 good calls: results so far are kept, source paused; the re-run does the rest."""
    source = _text_source(db_session, _sections(SENTENCES))
    proofs = {name: [text] for name, text in SENTENCES.items()}

    # Judge batch of 1: every chunk is judged and saved as soon as it is extracted.
    with pytest.raises(SourcePausedError):
        _run(
            db_session,
            source,
            _FlakyProvider(4, proofs=proofs),
            storage,
            **_pinned(knowledge_judge_batch_size=1),
        )
    saved = _count(db_session, KnowledgeCandidate)
    mark_source_paused(db_session, source.id)

    assert saved == 2  # two chunks were extracted, judged and saved before the 429s
    assert source.status is KnowledgeSourceStatus.EXTRACTING
    assert source.note == PAUSED_NOTE and source.error_message is None

    second = RuleProvider(proofs)
    outcome = _run(db_session, source, second, storage, **_pinned(knowledge_judge_batch_size=1))

    assert outcome is PipelineOutcome.READY
    assert len(second.extract_calls()) == 3  # only the chunks not yet analysed
    assert _count(db_session, KnowledgeChunk) == 5  # not rebuilt
    assert set(_candidates(db_session, source)) == set(SENTENCES.values())
    assert _count(db_session, KnowledgeCandidate) == 5  # no duplicates


def test_a_chunk_without_a_proof_point_is_not_analysed_again(
    db_session: Session, storage: LocalDiskStorage
) -> None:
    """"No proof point" is a saved result: a repeat run makes no AI call for that chunk."""
    source = _text_source(db_session, _sections({"Alpha": SENTENCES["Alpha"]}))
    _run(db_session, source, RuleProvider(), storage, **_pinned())  # the AI finds nothing
    assert source.status is KnowledgeSourceStatus.READY

    source.status = KnowledgeSourceStatus.UPLOADED  # what Retry does
    again = RuleProvider({"Alpha": [SENTENCES["Alpha"]]})
    _run(db_session, source, again, storage, **_pinned())

    assert again.calls == [] and _count(db_session, KnowledgeCandidate) == 0


def test_a_run_pauses_at_the_end_of_its_time_slice_with_progress_saved(
    db_session: Session, storage: LocalDiskStorage
) -> None:
    """After the time slice the run stops between chunks, keeps what it saved and pauses."""
    source = _text_source(db_session, _sections(SENTENCES))
    proofs = {name: [text] for name, text in SENTENCES.items()}
    ticks = iter(range(0, 100_000, 400))  # each look at the clock is 400 s later: slice is 600 s

    with pytest.raises(SourcePausedError):
        process_source(
            db_session,
            source.id,
            provider=RuleProvider(proofs),
            settings=get_settings().model_copy(update=_pinned(knowledge_judge_batch_size=1)),
            storage=storage,
            sleep=_no_sleep,
            monotonic=lambda: float(next(ticks)),
        )

    assert _count(db_session, KnowledgeCandidate) == 1
    assert source.status is not KnowledgeSourceStatus.FAILED


def test_the_note_shows_progress_every_ten_chunks(
    db_session: Session, storage: LocalDiskStorage
) -> None:
    """Twelve chunks: the note reads "Writing proof points: 10 of 12 chunks done." while running."""
    names = [f"Company{index}" for index in range(12)]
    sentences = {
        name: f"{name} Ltd cut reporting time by {20 + index}% for {100 + index} users."
        for index, name in enumerate(names)
    }
    source = _text_source(db_session, _sections(sentences))
    seen: list[str | None] = []

    class Watching(RuleProvider):
        """Records the source note at every call."""

        def generate(self, **kwargs: Any) -> Any:
            seen.append(source.note)
            return super().generate(**kwargs)

    _run(
        db_session,
        source,
        Watching({name: [text] for name, text in sentences.items()}),
        storage,
        **_pinned(knowledge_max_ai_calls_per_source=100),
    )

    assert "Writing proof points: 10 of 12 chunks done." in seen
