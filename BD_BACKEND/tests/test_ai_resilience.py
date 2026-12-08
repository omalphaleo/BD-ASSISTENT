"""Tests for the drafting circuit breaker and concurrency cap in app/ai/resilience.py (M4-A4).

Needed because an outage must make draft jobs fail fast and stay retryable instead of each lead
waiting out its own retries, and a burst must not exceed the concurrency cap. A fake clock moves
time without waiting; no database, no provider and no real sleeping beyond a few milliseconds.
"""

import threading
import time

import pytest

from app.ai import resilience
from app.ai.adapter import AiInvalidOutputError, AiUnavailableError
from app.ai.resilience import BreakerState, CircuitBreaker, DraftCallGuard

THRESHOLD = 3
COOLDOWN = 60.0


class FakeClock:
    """A clock the test moves by hand, standing in for time.monotonic."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _breaker(clock: FakeClock) -> CircuitBreaker:
    """A breaker with a small threshold and the fake clock."""
    return CircuitBreaker(failure_threshold=THRESHOLD, cooldown_seconds=COOLDOWN, clock=clock)


def _fail(breaker: CircuitBreaker, times: int) -> None:
    """Report `times` consecutive provider failures."""
    for _ in range(times):
        breaker.before_call()
        breaker.record_failure()


def test_breaker_stays_closed_below_the_threshold() -> None:
    """Fewer failures than the threshold leave the breaker closed and calls allowed."""
    clock = FakeClock()
    breaker = _breaker(clock)

    _fail(breaker, THRESHOLD - 1)

    assert breaker.state == BreakerState.CLOSED
    breaker.before_call()  # does not raise


def test_breaker_opens_at_the_threshold_and_refuses_calls() -> None:
    """The threshold-th consecutive failure opens the breaker; the next call fails at once."""
    clock = FakeClock()
    breaker = _breaker(clock)

    _fail(breaker, THRESHOLD)

    assert breaker.state == BreakerState.OPEN
    with pytest.raises(AiUnavailableError):
        breaker.before_call()


def test_open_breaker_error_says_how_long_to_wait(caplog: pytest.LogCaptureFixture) -> None:
    """An open breaker's error names the seconds left and the rejection is logged as a warning."""
    clock = FakeClock()
    breaker = _breaker(clock)
    _fail(breaker, THRESHOLD)
    clock.now += 20  # 40 of the 60 cooldown seconds remain

    with caplog.at_level("WARNING", logger="app.ai.resilience"):
        with pytest.raises(AiUnavailableError, match="retry after 40 seconds"):
            breaker.before_call()

    assert "ai_breaker_rejected_call retry_after_seconds=40" in caplog.text


def test_a_success_resets_the_failure_count() -> None:
    """Failures must be consecutive: a success in between starts the count again."""
    clock = FakeClock()
    breaker = _breaker(clock)
    _fail(breaker, THRESHOLD - 1)
    breaker.record_success()

    _fail(breaker, THRESHOLD - 1)

    assert breaker.state == BreakerState.CLOSED


def test_after_the_cooldown_one_probe_is_allowed_and_others_wait() -> None:
    """Once cooled down exactly one caller probes; a second caller still fails fast."""
    clock = FakeClock()
    breaker = _breaker(clock)
    _fail(breaker, THRESHOLD)
    clock.now += COOLDOWN

    breaker.before_call()  # the probe

    assert breaker.state == BreakerState.HALF_OPEN
    with pytest.raises(AiUnavailableError):
        breaker.before_call()


def test_a_successful_probe_closes_the_breaker() -> None:
    """When the probe succeeds the breaker closes and calls flow again."""
    clock = FakeClock()
    breaker = _breaker(clock)
    _fail(breaker, THRESHOLD)
    clock.now += COOLDOWN
    breaker.before_call()

    breaker.record_success()

    assert breaker.state == BreakerState.CLOSED
    breaker.before_call()


def test_a_failed_probe_reopens_the_breaker_for_another_cooldown() -> None:
    """When the probe fails the breaker opens again and waits a full new cool-down."""
    clock = FakeClock()
    breaker = _breaker(clock)
    _fail(breaker, THRESHOLD)
    clock.now += COOLDOWN
    breaker.before_call()
    breaker.record_failure()

    assert breaker.state == BreakerState.OPEN
    clock.now += COOLDOWN - 1
    with pytest.raises(AiUnavailableError):
        breaker.before_call()


def test_guard_returns_the_result_and_counts_a_success() -> None:
    """A normal call returns its value and leaves the breaker closed."""
    guard = DraftCallGuard(max_concurrency=2)

    assert guard.run(lambda: 42) == 42
    assert guard.breaker.state == BreakerState.CLOSED


def test_guard_counts_unavailable_as_failure_and_opens_after_the_threshold() -> None:
    """Repeated AiUnavailableError opens the breaker; the next call is refused without running."""
    clock = FakeClock()
    guard = DraftCallGuard(max_concurrency=2, breaker=_breaker(clock))

    def outage() -> None:
        raise AiUnavailableError("down")

    for _ in range(THRESHOLD):
        with pytest.raises(AiUnavailableError):
            guard.run(outage)
    ran: list[bool] = []

    with pytest.raises(AiUnavailableError):
        guard.run(lambda: ran.append(True))

    assert ran == []  # the breaker refused before calling


def test_guard_treats_an_unusable_answer_as_proof_the_provider_is_up() -> None:
    """AiInvalidOutputError passes through but does not count toward opening the breaker."""
    clock = FakeClock()
    guard = DraftCallGuard(max_concurrency=2, breaker=_breaker(clock))

    def bad_answer() -> None:
        raise AiInvalidOutputError("not json")

    for _ in range(THRESHOLD + 2):
        with pytest.raises(AiInvalidOutputError):
            guard.run(bad_answer)

    assert guard.breaker.state == BreakerState.CLOSED


def test_guard_unexpected_error_counts_as_a_failure_and_is_not_swallowed() -> None:
    """A bug inside the call propagates unchanged and counts as a failure (never a stuck probe)."""
    clock = FakeClock()
    guard = DraftCallGuard(max_concurrency=2, breaker=_breaker(clock))

    def bug() -> None:
        raise RuntimeError("bug")

    for _ in range(THRESHOLD):
        with pytest.raises(RuntimeError):
            guard.run(bug)

    assert guard.breaker.state == BreakerState.OPEN


def test_the_process_guard_is_shared_and_the_first_cap_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every engine in one worker shares one guard; a later, different cap does not replace it."""
    monkeypatch.setattr(resilience, "_process_guard", None)

    first = resilience.get_process_guard(2)
    second = resilience.get_process_guard(9)

    assert first is second


def test_guard_never_runs_more_calls_at_once_than_the_cap() -> None:
    """With a cap of 2 and six threads, at most two calls are inside the guard at once."""
    guard = DraftCallGuard(max_concurrency=2)
    lock = threading.Lock()
    active = 0
    peak = 0

    def call() -> None:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)  # hold the slot long enough for the others to queue up
        with lock:
            active -= 1

    threads = [threading.Thread(target=lambda: guard.run(call)) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert peak == 2
