"""Tests that the word limits ignore the signature and the footer (T-523 follow-up).

Needed because the company signature (logo line aside: title, website, LinkedIn, location,
tagline) adds a dozen words to every email; counting them would shorten the real text a rep may
write and could push a clean draft over its limit. Check 2 and the AI's word budget must count
only the body before the signature, and must still count the whole body when it has no such
shape. Pure text checks on synthetic emails; no database is used.
"""

from dataclasses import replace

from factories.ai import DEFAULT_LEAD, DEFAULT_REP, make_email, structure_spec

from app.ai import validators
from app.ai.composer import fixed_word_count
from app.ai.contracts import CheckStatus, RepSignature

# A rep with every company detail filled, so the signature is as long as it can get.
LONG_SIGNATURE_REP = RepSignature(
    name="Sam Rivera",
    title="Business Development Manager",
    company_line="Alphaleo",
    phone="+1 555 0100",
    company_website="https://alphaleo.tech/",
    company_linkedin="https://www.linkedin.com/company/alphaleo/home/",
    company_location="Hyderabad, Telangana",
    company_tagline="Salesforce consulting that keeps your CRM simple and useful",
)


def _email_with_ai_words(step: int, ai_words: int, rep: RepSignature):  # noqa: ANN202
    """A step 1 email whose AI text (opening plus relevance) has exactly `ai_words` words."""
    sections = {"opening": "word", "relevance": " ".join(["word"] * (ai_words - 1))}
    return make_email(step, ai_sections=sections, rep=rep)


def test_words_before_signature_leaves_out_the_signature_and_the_footer() -> None:
    """The count is the greeting, AI text and call to action only: signature and footer excluded."""
    spec = structure_spec(1)
    email = make_email(1, rep=LONG_SIGNATURE_REP)
    paragraphs = email.body.split("\n\n")

    counted = validators.words_before_signature(email.body, spec)

    assert counted == sum(len(p.split()) for p in paragraphs[:-2])
    assert counted < len(email.body.split())


def test_a_longer_signature_does_not_change_the_count() -> None:
    """The same text gives the same count whether the signature is short or has every detail."""
    spec = structure_spec(1)
    short = make_email(1, rep=RepSignature("Sam Rivera", None, "Alphaleo", None))
    long = make_email(1, rep=LONG_SIGNATURE_REP)

    assert validators.words_before_signature(
        short.body, spec
    ) == validators.words_before_signature(long.body, spec)
    assert len(long.body.split()) > len(short.body.split())


def test_the_limit_is_judged_on_the_text_before_the_signature() -> None:
    """Exactly the accepted maximum before the signature passes even with a long signature;
    one more word is a length warning.
    """
    spec = structure_spec(1)
    accepted = validators.max_accepted_words(spec.max_words)
    fixed = fixed_word_count(spec, DEFAULT_LEAD, LONG_SIGNATURE_REP)

    at_limit = _email_with_ai_words(1, accepted - fixed, LONG_SIGNATURE_REP)
    over = _email_with_ai_words(1, accepted - fixed + 1, LONG_SIGNATURE_REP)

    assert validators.check_length_limits(at_limit, spec).status == CheckStatus.PASSED
    flagged = validators.check_length_limits(over, spec)
    assert flagged.status == CheckStatus.WARNING
    assert f"the limit is {spec.max_words}" in flagged.message


def test_the_minimum_target_is_not_met_by_signature_words() -> None:
    """A body one word short of the target is still short, however long its signature is."""
    spec = structure_spec(1)
    assert spec.min_words is not None
    fixed = fixed_word_count(spec, DEFAULT_LEAD, LONG_SIGNATURE_REP)

    short = _email_with_ai_words(1, spec.min_words - fixed - 1, LONG_SIGNATURE_REP)
    enough = _email_with_ai_words(1, spec.min_words - fixed, LONG_SIGNATURE_REP)

    assert len(short.body.split()) > spec.min_words  # the whole body would have passed
    short_outcome = validators.check_length_limits(short, spec)
    assert short_outcome.status == CheckStatus.WARNING
    assert f"at least {spec.min_words}" in short_outcome.message
    assert validators.check_length_limits(enough, spec).status == CheckStatus.PASSED


def test_the_ai_word_budget_does_not_depend_on_the_signature() -> None:
    """The fixed word count (and so the AI's budget) is the same for any rep signature."""
    spec = structure_spec(1)

    assert fixed_word_count(spec, DEFAULT_LEAD, DEFAULT_REP) == fixed_word_count(
        spec, DEFAULT_LEAD, LONG_SIGNATURE_REP
    )


def test_a_body_without_the_signature_and_footer_shape_is_counted_whole() -> None:
    """A plain run of words (no footer with the opt-out word) keeps the old whole-body count."""
    spec = structure_spec(1)
    body = " ".join(["word"] * 50)

    assert validators.words_before_signature(body, spec) == 50
    assert validators.words_before_signature(f"{body}\n\nSign-off words here", spec) == 53


def test_a_structure_without_a_signature_section_is_counted_whole() -> None:
    """With no signature section there is nothing to stop at, so every word counts."""
    spec = structure_spec(1)
    without = replace(spec, sections=tuple(s for s in spec.sections if s.name != "signature"))
    email = make_email(1)

    assert validators.words_before_signature(email.body, without) == len(email.body.split())
