"""Draft, check and redraft: keep the best of at most three tries (T-697).

Needed so a local model's broken rules are sent back to it, with a fixed upper cost per lead.
engine.py supplies how to draft and how to check; nothing here touches a database or a model.
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from app.ai.adapter import (
    AiDraftAttemptsExhaustedError,
    AiInvalidOutputError,
    AiUnavailableError,
)
from app.ai.composer import fixed_word_count
from app.ai.contracts import LeadFacts, RepSignature
from app.ai.draft_rules import DraftLimits, Violation
from app.ai.validators import StructureSpec

# The first draft and two retries. This replaces the draft job's own single regeneration.
MAX_DRAFT_ATTEMPTS: Final = 3
# Feedback is capped at 500 characters, so only the first few findings are sent.
MAX_FEEDBACK_VIOLATIONS: Final = 6


@dataclass(frozen=True, slots=True)
class CheckedDraft[ResultT]:
    """The best draft, its broken rules and what it cost."""

    result: ResultT
    violations: tuple[Violation, ...]
    attempts: int
    seconds: float


def draft_limits(
    structures: Sequence[StructureSpec], lead: LeadFacts, rep: RepSignature
) -> DraftLimits:
    """Word limits for the AI text: each email's limit minus its fixed words."""
    fixed = [fixed_word_count(structure, lead, rep) for structure in structures]
    first, one, two = structures
    return DraftLimits(
        ai_min=max((first.min_words or 0) - fixed[0], 0),
        ai_max=max(first.max_words - fixed[0], 0),
        follow_up_max=(max(one.max_words - fixed[1], 0), max(two.max_words - fixed[2], 0)),
    )


def _rank(violations: Sequence[Violation]) -> tuple[int, int]:
    """Fewer unsupported statements first, then fewer broken rules."""
    return sum(v.unsupported for v in violations), len(violations)


def best_of_attempts[ResultT](
    draft: Callable[[list[Violation]], ResultT],
    check: Callable[[ResultT], list[Violation]],
) -> CheckedDraft[ResultT]:
    """Draft until the check passes or the attempts run out.

    Args:
        draft: makes one draft, given the previous try's violations.
        check: lists what is wrong with a draft.

    Returns:
        The draft with the fewest unsupported statements, then the fewest violations.

    Raises:
        AiDraftAttemptsExhaustedError: no attempt gave a usable answer.
        AiUnavailableError: the provider failed before any usable answer.
    """
    started = time.perf_counter()
    best: tuple[ResultT, list[Violation]] | None = None
    feedback: list[Violation] = []
    attempts = 0
    while attempts < MAX_DRAFT_ATTEMPTS:
        attempts += 1
        try:
            result = draft(feedback)
        except AiInvalidOutputError:
            continue
        except AiUnavailableError:
            if best is None:
                raise
            break  # keep the usable draft we already have
        violations = check(result)
        if best is None or _rank(violations) < _rank(best[1]):
            best = (result, violations)
        if not violations:
            break
        feedback = violations
    if best is None:
        raise AiDraftAttemptsExhaustedError("no usable draft after every attempt")
    return CheckedDraft(best[0], tuple(best[1]), attempts, time.perf_counter() - started)
