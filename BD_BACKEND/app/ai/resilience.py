"""Circuit breaker and concurrency cap for the drafting call (M4-A4, plan section 9).

Needed so an AI outage or a rate limit does not make every lead of a large campaign wait through
its own full retry window, and so a burst of draft jobs cannot hammer a rate-limited provider.
DraftCallGuard wraps the one model call that drafting makes: at most N calls run at once in this
process, and after a run of failures the breaker opens and further calls fail at once with
AiUnavailableError (which the campaigns side already treats as "retryable, never half written").
After a cool-down one probe call is let through to test whether the provider is back. State is
per worker process by design (approved M4-A4 decision 1): no shared storage, no new table. Only
drafting uses it; NL search and embeddings keep their own behaviour.
"""

import logging
import math
import threading
import time
from collections.abc import Callable
from enum import StrEnum

from app.ai.adapter import AiInvalidOutputError, AiUnavailableError

logger = logging.getLogger(__name__)

# Approved M4-A4 proposals; tune after the live-key run. The cap is read from the
# `ai.draft_max_concurrency` setting by the engine, with this as the default.
BREAKER_FAILURE_THRESHOLD = 5
BREAKER_COOLDOWN_SECONDS = 60.0
DEFAULT_DRAFT_MAX_CONCURRENCY = 3


class BreakerState(StrEnum):
    """Where the breaker is: letting calls through, refusing them, or testing one."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    """Counts consecutive provider failures and refuses calls while the provider looks down.

    Thread-safe. `clock` is injectable so tests can move time without waiting.
    """

    def __init__(
        self,
        failure_threshold: int = BREAKER_FAILURE_THRESHOLD,
        cooldown_seconds: float = BREAKER_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._failure_threshold = failure_threshold
        self._cooldown_seconds = cooldown_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self._opened_at: float | None = None
        self._probe_in_flight = False

    @property
    def state(self) -> BreakerState:
        """The current state, for tests and logs."""
        with self._lock:
            if self._opened_at is None:
                return BreakerState.CLOSED
            if self._probe_in_flight or self._cooled_down():
                return BreakerState.HALF_OPEN
            return BreakerState.OPEN

    def _cooled_down(self) -> bool:
        """True once the cool-down since the breaker opened has passed (lock held by caller)."""
        assert self._opened_at is not None
        return self._clock() - self._opened_at >= self._cooldown_seconds

    def _seconds_until_probe(self) -> int:
        """Whole seconds until a probe call is allowed, at least 1 (lock held by caller)."""
        assert self._opened_at is not None
        remaining = self._cooldown_seconds - (self._clock() - self._opened_at)
        return max(1, math.ceil(remaining))

    def before_call(self) -> None:
        """Let a call through, or refuse it while the breaker is open.

        After the cool-down exactly one caller becomes the probe; the others keep failing fast
        until the probe reports back.

        Raises:
            AiUnavailableError: the breaker is open, or a probe call is already running. The
                message says how many seconds to wait, so a manual retry that sent nothing to the
                provider can be explained.
        """
        with self._lock:
            if self._opened_at is None:
                return
            if self._probe_in_flight or not self._cooled_down():
                retry_after = self._seconds_until_probe()
                logger.warning("ai_breaker_rejected_call retry_after_seconds=%d", retry_after)
                raise AiUnavailableError(
                    f"AI circuit breaker open: retry after {retry_after} seconds"
                )
            self._probe_in_flight = True
            logger.info("ai_breaker_probe_started")

    def record_success(self) -> None:
        """The provider answered: close the breaker and forget earlier failures."""
        with self._lock:
            if self._opened_at is not None:
                logger.info("ai_breaker_closed")
            self._consecutive_failures = 0
            self._opened_at = None
            self._probe_in_flight = False

    def record_failure(self) -> None:
        """The provider did not answer: count it, and open (or re-open) the breaker at the limit."""
        with self._lock:
            self._consecutive_failures += 1
            was_probe = self._probe_in_flight
            self._probe_in_flight = False
            if was_probe or self._consecutive_failures >= self._failure_threshold:
                self._opened_at = self._clock()
                logger.warning(
                    "ai_breaker_opened consecutive_failures=%d cooldown_seconds=%d",
                    self._consecutive_failures,
                    self._cooldown_seconds,
                )


class DraftCallGuard:
    """Runs a drafting call under the concurrency cap and the circuit breaker."""

    def __init__(
        self,
        max_concurrency: int = DEFAULT_DRAFT_MAX_CONCURRENCY,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._slots = threading.BoundedSemaphore(max(1, max_concurrency))
        self.breaker = breaker or CircuitBreaker()

    def run[ResultT](self, call: Callable[[], ResultT]) -> ResultT:
        """Run `call` if the breaker allows it, waiting for a free slot first.

        An answer the app cannot use (AiInvalidOutputError) still proves the provider is
        reachable, so it counts as a success for the breaker; only "unavailable" counts as failure.

        Raises:
            AiUnavailableError: the breaker is open, or `call` raised it.
            AiInvalidOutputError: `call` raised it (passed through).
        """
        self.breaker.before_call()
        with self._slots:
            try:
                result = call()
            except AiUnavailableError:
                self.breaker.record_failure()
                raise
            except AiInvalidOutputError:
                self.breaker.record_success()
                raise
            except BaseException:
                # Anything else (a bug) must not leave a probe stuck "in flight" forever.
                self.breaker.record_failure()
                raise
        self.breaker.record_success()
        return result


# One guard per worker process. The cap is fixed by the first engine that asks for it; changing
# `ai.draft_max_concurrency` takes effect when the worker restarts.
_process_guard: DraftCallGuard | None = None
_process_guard_lock = threading.Lock()


def get_process_guard(max_concurrency: int) -> DraftCallGuard:
    """Return this process's shared guard, creating it with `max_concurrency` on first use."""
    global _process_guard
    with _process_guard_lock:
        if _process_guard is None:
            _process_guard = DraftCallGuard(max_concurrency)
        return _process_guard
