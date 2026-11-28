"""The only place W2 (campaigns) reaches W1's real drafting engine.

Needed so the draft job never imports ai/engine.py directly: tests hand it a fake engine, and the
job asks this file for the real one (integration step I1, M4-B6). Until then get_drafting_engine()
returns a stub that raises NotImplementedError, as imports/wiring.py did in M2. Keeping the one
future import here lets the seam test allow exactly one edge from campaigns into ai.engine.
"""

from collections.abc import Mapping

from sqlalchemy.orm import Session

from app.ai.contracts import (
    CheckOutcome,
    DraftedEmail,
    DraftedSequence,
    DraftingEngine,
    DraftRequest,
    LeadFacts,
    RepSignature,
    ValidationRequest,
)

NOT_WIRED_MESSAGE = "The drafting engine is wired in M4-B6 (integration step I1)"


class _UnwiredDraftingEngine:
    """Stand-in engine whose every method raises until the real engine is wired (I1)."""

    def draft_sequence(self, session: Session, request: DraftRequest) -> DraftedSequence:
        """Always raises, because the real engine is not wired yet.

        Raises:
            NotImplementedError: Always, until M4-B6.
        """
        raise NotImplementedError(NOT_WIRED_MESSAGE)

    def render_email(
        self,
        session: Session,
        step: int,
        ai_sections: Mapping[str, str],
        lead: LeadFacts,
        rep: RepSignature,
    ) -> DraftedEmail:
        """Always raises, because the real engine is not wired yet.

        Raises:
            NotImplementedError: Always, until M4-B6.
        """
        raise NotImplementedError(NOT_WIRED_MESSAGE)

    def validate_email(self, session: Session, request: ValidationRequest) -> list[CheckOutcome]:
        """Always raises, because the real engine is not wired yet.

        Raises:
            NotImplementedError: Always, until M4-B6.
        """
        raise NotImplementedError(NOT_WIRED_MESSAGE)


def get_drafting_engine() -> DraftingEngine:
    """Return the engine the draft job should call (a stub that raises until M4-B6)."""
    return _UnwiredDraftingEngine()
