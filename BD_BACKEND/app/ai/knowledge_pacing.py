"""Pacing and rate-limit retries for every Groq call of the knowledge pipeline (T-623).

Needed because Groq allows only about 10 requests per minute on the knowledge model: calls sent
back to back were answered with 429 and the whole source failed. AiPacer is the one door all
knowledge calls (proof-point extraction and the judge pass) go through. It keeps the start of a
call at least KNOWLEDGE_AI_MIN_GAP_SECONDS after the start of the previous one (monotonic clock;
the time a call itself takes counts towards the gap), and when the provider says "slow down" or
fails transiently it waits and repeats the same call, up to MAX_RETRIES times. Non-rate-limit
errors (bad key, bad model, bad answer) pass through untouched. Per worker process: the pacer
is shared by every source that process works on.
T-668: it never sleeps for a wait over MAX_WAIT_SECONDS (the caller schedules a later run), never
sleeps or starts a call past the run's deadline, and logs one line per call and per wait.
"""

import logging
import time
from collections.abc import Callable
from typing import Final

from app.ai.adapter import AiUnavailableError, TransientProviderError
from app.config import Settings

logger = logging.getLogger(__name__)

MAX_RETRIES: Final = 5
# Waits used when the provider gives no hint (seconds), one per retry.
FALLBACK_WAITS: Final = (5.0, 10.0, 20.0, 40.0, 60.0)
# A longer wait asked by the provider is not slept; the source is paused until then (T-668).
MAX_WAIT_SECONDS: Final = 60.0
# Added to the wait the provider suggests, so the retry lands just after the window reopens.
HINT_MARGIN_SECONDS: Final = 1.0


class AiBusyError(AiUnavailableError):
    """The provider kept refusing or failing transiently, or asked for a long wait (not permanent).

    The pipeline pauses the source on this error instead of failing it. `retry_after_seconds` is
    the provider's own hint, if any; `daily_limit` is True when a per-day limit was reached.
    """

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: float | None = None,
        daily_limit: bool = False,
    ) -> None:
        """Keep what the caller needs to schedule the next run."""
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.daily_limit = daily_limit


class AiSliceEndedError(AiBusyError):
    """The run's time is up: the next wait or call would go past its deadline (T-668)."""


def retry_wait_seconds(error: TransientProviderError, retry_number: int) -> float:
    """Seconds to wait before retry number `retry_number` (1 for the first retry).

    The provider's hint plus one second when it gave one, else 5, 10, 20, 40, 60 seconds.
    """
    if error.retry_after_seconds is not None:
        return error.retry_after_seconds + HINT_MARGIN_SECONDS
    return FALLBACK_WAITS[min(retry_number, len(FALLBACK_WAITS)) - 1]


class AiPacer:
    """Spaces knowledge AI calls and retries the same call on rate limits."""

    def __init__(
        self,
        min_gap_seconds: float,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Set the gap and the clock and sleep functions (tests pass fakes)."""
        self._min_gap = min_gap_seconds
        self._monotonic = monotonic
        self._sleep = sleep
        self._last_start: float | None = None

    def now(self) -> float:
        """The pacer's clock; deadlines given to call() are measured on it."""
        return self._monotonic()

    def _wait(self, seconds: float, reason: str, deadline: float | None) -> None:
        """Sleep and log it, unless the wait would reach the deadline.

        Raises:
            AiSliceEndedError: the wait does not fit before `deadline`.
        """
        if deadline is not None and self._monotonic() + seconds >= deadline:
            logger.info(
                "knowledge ai wait not taken seconds=%.1f reason=%s slice_ended", seconds, reason
            )
            raise AiSliceEndedError("the time slice ended")
        logger.info("knowledge ai wait seconds=%.1f reason=%s", seconds, reason)
        self._sleep(seconds)

    def _wait_for_slot(self, deadline: float | None) -> None:
        """Sleep until the previous call started at least the minimum gap ago, then claim it.

        Raises:
            AiSliceEndedError: the call could not start before `deadline`.
        """
        if deadline is not None and self._monotonic() >= deadline:
            raise AiSliceEndedError("the time slice ended")
        if self._last_start is not None:
            remaining = self._last_start + self._min_gap - self._monotonic()
            if remaining > 0:
                self._wait(remaining, "pacing", deadline)
        self._last_start = self._monotonic()

    def call[ResultT](
        self,
        attempt: Callable[[], ResultT],
        *,
        label: str = "",
        deadline: float | None = None,
    ) -> ResultT:
        """Run `attempt` (one model call) paced, retrying it on a transient failure.

        `attempt` must make exactly one provider call without retrying by itself. A failed
        attempt is not a result: the caller counts a chunk only when this returns. `label` names
        the call in the log (chunk numbers only). No wait or call starts past `deadline`.

        Raises:
            AiBusyError: still failing transiently after MAX_RETRIES retries, or the provider
                asked for a wait over MAX_WAIT_SECONDS.
            AiSliceEndedError: the deadline was reached.
            AiUnavailableError: a permanent provider error (not retried).
            AiInvalidOutputError: the provider answered with an unusable format (not retried).
        """
        retries = 0
        while True:
            self._wait_for_slot(deadline)
            started = self._monotonic()
            try:
                result = attempt()
            except Exception as error:
                cause = error.__cause__
                self._log_call(label, started, type(cause or error).__name__)
                if not isinstance(error, AiUnavailableError) or not isinstance(
                    cause, TransientProviderError
                ):
                    raise  # a permanent error: fail with the clear message, as before
                reason = "daily_limit" if cause.daily_limit else "ai_busy"
                hint = cause.retry_after_seconds
                if hint is not None and hint > MAX_WAIT_SECONDS:
                    logger.info(
                        "knowledge ai wait not taken seconds=%.1f reason=%s too_long", hint, reason
                    )
                    raise AiBusyError(
                        "the AI service asked for a long wait",
                        retry_after_seconds=hint,
                        daily_limit=cause.daily_limit,
                    ) from cause
                if retries >= MAX_RETRIES:
                    raise AiBusyError(
                        "the AI service stayed busy",
                        retry_after_seconds=hint,
                        daily_limit=cause.daily_limit,
                    ) from cause
                retries += 1
                self._wait(retry_wait_seconds(cause, retries), reason, deadline)
            else:
                self._log_call(label, started, "ok")
                return result

    def _log_call(self, label: str, started: float, result: str) -> None:
        """One line per model call: what it was for, how long it took, how it ended."""
        logger.info(
            "knowledge ai call %s duration_s=%.1f result=%s",
            label,
            self._monotonic() - started,
            result,
        )


_SHARED: dict[float, AiPacer] = {}


def shared_pacer(settings: Settings) -> AiPacer:
    """The process-wide pacer for this gap, so every source in one worker shares one clock."""
    gap = settings.knowledge_ai_min_gap_seconds
    if gap not in _SHARED:
        _SHARED[gap] = AiPacer(gap)
    return _SHARED[gap]
