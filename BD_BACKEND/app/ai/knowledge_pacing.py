"""Pacing and rate-limit retries for every Groq call of the knowledge pipeline (T-623).

Needed because Groq allows only about 10 requests per minute on the knowledge model: calls sent
back to back were answered with 429 and the whole source failed. AiPacer is the one door all
knowledge calls (proof-point extraction and the judge pass) go through. It keeps the start of a
call at least KNOWLEDGE_AI_MIN_GAP_SECONDS after the start of the previous one (monotonic clock;
the time a call itself takes counts towards the gap), and when the provider says "slow down" or
fails transiently it waits and repeats the same call, up to MAX_RETRIES times. Non-rate-limit
errors (bad key, bad model, bad answer) pass through untouched. Per worker process: the pacer
is shared by every source that process works on.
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
# Added to the wait the provider suggests, so the retry lands just after the window reopens.
HINT_MARGIN_SECONDS: Final = 1.0


class AiBusyError(AiUnavailableError):
    """The provider kept refusing or failing transiently through every retry (not permanent).

    The pipeline pauses the source on this error instead of failing it.
    """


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

    def _wait_for_slot(self) -> None:
        """Sleep until the previous call started at least the minimum gap ago, then claim it."""
        if self._last_start is not None:
            remaining = self._last_start + self._min_gap - self._monotonic()
            if remaining > 0:
                self._sleep(remaining)
        self._last_start = self._monotonic()

    def call[ResultT](self, attempt: Callable[[], ResultT]) -> ResultT:
        """Run `attempt` (one model call) paced, retrying it on a transient failure.

        `attempt` must make exactly one provider call without retrying by itself. A failed
        attempt is not a result: the caller counts a chunk only when this returns.

        Raises:
            AiBusyError: still failing transiently after MAX_RETRIES retries.
            AiUnavailableError: a permanent provider error (not retried).
            AiInvalidOutputError: the provider answered with an unusable format (not retried).
        """
        retries = 0
        while True:
            self._wait_for_slot()
            try:
                return attempt()
            except AiUnavailableError as error:
                cause = error.__cause__
                if not isinstance(cause, TransientProviderError):
                    raise  # a permanent error: fail with the clear message, as before
                if retries >= MAX_RETRIES:
                    raise AiBusyError("the AI service stayed busy") from cause
                retries += 1
                wait = retry_wait_seconds(cause, retries)
                logger.info("knowledge ai call will retry retry=%s wait_s=%.1f", retries, wait)
                self._sleep(wait)


_SHARED: dict[float, AiPacer] = {}


def shared_pacer(settings: Settings) -> AiPacer:
    """The process-wide pacer for this gap, so every source in one worker shares one clock."""
    gap = settings.knowledge_ai_min_gap_seconds
    if gap not in _SHARED:
        _SHARED[gap] = AiPacer(gap)
    return _SHARED[gap]
