"""The only place W2 (campaigns) reaches W1's real drafting engine (integration step I1, M4-B6).

Needed so the draft job and the review routes never import ai/engine.py directly: tests hand
them a fake engine, and production code asks this file for the engine to use. With a Groq key
set, or AI_PROVIDER=ollama, it returns the real engine. Otherwise it returns the real engine too,
which then reports "AI unavailable" (the sequence stays retryable), except when the app runs in
development: there it returns a sample engine (campaigns.sample_engine) so the whole flow can be
tried locally before a key exists. That fallback is never used in production, so a missing key can
never be hidden behind stand-in text (D-062). Keeping the one import of ai.engine here lets the
seam test allow exactly one edge from campaigns into ai.engine.
"""

import logging

from app.ai.adapter import AiInvalidOutputError, AiUnavailableError
from app.ai.contracts import DraftingEngine
from app.ai.engine import AiDraftingEngine
from app.campaigns.sample_engine import SampleDraftingEngine
from app.config import AiProviderName, Settings, get_settings

logger = logging.getLogger(__name__)

DEVELOPMENT_ENV = "development"


def _has_provider(settings: Settings) -> bool:
    """Whether a model can be called: Ollama needs no key, Groq needs a non-empty one."""
    if settings.ai_provider == AiProviderName.OLLAMA:
        return True
    key = settings.groq_api_key
    return key is not None and bool(key.get_secret_value())


def get_drafting_engine() -> DraftingEngine:
    """Return the engine the draft job and the review routes should call.

    The real engine builds its provider on first use, so creating it needs no key; a missing key
    surfaces as AiUnavailableError when a draft is requested.

    Returns:
        The sample engine in development without a key; otherwise the real engine.
    """
    settings = get_settings()
    real = AiDraftingEngine(settings=settings)
    if not _has_provider(settings) and settings.app_env == DEVELOPMENT_ENV:
        logger.warning("drafting_with_sample_engine reason=no_api_key")
        return SampleDraftingEngine(real)
    # Only whether a provider is usable is logged, never the key itself.
    logger.info(
        "drafting_with_real_engine provider=%s configured=%s",
        settings.ai_provider,
        _has_provider(settings),
    )
    return real


# Re-exported so outreach reaches the AI seam through campaigns, never app.ai directly.
__all__ = [
    "AiInvalidOutputError",
    "AiUnavailableError",
    "DraftingEngine",
    "get_drafting_engine",
]
