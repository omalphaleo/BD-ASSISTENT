"""Tests of the 30 percent word-limit tolerance in check 2 (T-325).

Needed because a body only a little over its word limit is easy to trim and must not be flagged,
while one far over it (200 words against a limit of 120) still must. The tolerance is a share of
the step's own limit, so the same rule covers the first email and both follow-ups. Pure text
checks on synthetic emails; no database is used.
"""

import pytest
from factories.ai import make_email, structure_spec

from app.ai import validators
from app.ai.contracts import CheckStatus


@pytest.mark.parametrize(
    ("limit", "accepted"),
    [(100, 130), (120, 156), (70, 91), (50, 65)],
)
def test_accepted_words_is_the_limit_plus_30_percent(limit: int, accepted: int) -> None:
    """The accepted maximum is the limit plus 30 percent, rounded down."""
    assert validators.max_accepted_words(limit) == accepted


def _length_outcome(step: int, words: int):
    """Run check 2 on an email of exactly `words` body words for the given step."""
    email = make_email(step, body=" ".join(["word"] * words))
    return validators.check_length_limits(email, structure_spec(step))


@pytest.mark.parametrize(("step", "limit"), [(1, 120), (2, 70), (3, 50)])
def test_a_body_within_the_tolerance_passes_but_one_word_more_is_flagged(
    step: int, limit: int
) -> None:
    """At limit+30% the body passes; one word beyond it is a length warning."""
    accepted = validators.max_accepted_words(limit)
    assert _length_outcome(step, accepted).status == CheckStatus.PASSED
    over = _length_outcome(step, accepted + 1)
    assert over.status == CheckStatus.WARNING
    assert f"the limit is {limit}" in over.message


def test_140_words_against_120_is_manageable_and_200_is_not() -> None:
    """The reported example: 140 words in a first email passes, 200 words is flagged."""
    assert _length_outcome(1, 140).status == CheckStatus.PASSED
    assert _length_outcome(1, 200).status == CheckStatus.WARNING
