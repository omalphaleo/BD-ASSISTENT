"""Tests that the composer and validator 1 agree on the fixed signature text (T-525).

Needed because the composer drops a signature line whose value is empty, and check 1 ("fixed text
must match") once required that line anyway, so real drafts failed with "Fixed text missing or
changed: signature". Both now use app.ai.fixed_text; these tests build emails with the real
composer for reps with and without each company detail and run the real check on them. Pure
text, no database.
T-530 adds the changed-footer cases for the old and new default templates."""

from dataclasses import replace
from itertools import product

import pytest
from factories.ai import CLEAN_AI_SECTIONS, CLEAN_SUBJECT, DEFAULT_LEAD, structure_spec

from app.ai import validators
from app.ai.composer import compose_email
from app.ai.contracts import CheckStatus, RepSignature
from app.ai.fixed_text import fill_tokens, line_may_be_dropped, token_values
from app.ai.validators import StructureSpec

# The first email's AI sections as the real flow supplies them: the subject is one of them.
FIRST_EMAIL_SECTIONS = {**CLEAN_AI_SECTIONS[1], "subject": CLEAN_SUBJECT}

_DETAILS = {
    "company_website": "https://alphaleo.tech/",
    "company_linkedin": "https://www.linkedin.com/company/alphaleo/home/",
    "company_location": "Hyderabad, Telangana",
    "company_tagline": "Simple CRM",
}


@pytest.mark.parametrize("present", list(product([True, False], repeat=len(_DETAILS))))
def test_every_composed_signature_passes_the_required_sections_check(
    present: tuple[bool, ...],
) -> None:
    """Whichever company details are set or missing, the composed email passes check 1."""
    details = {k: v for (k, v), on in zip(_DETAILS.items(), present, strict=True) if on}
    rep = RepSignature("Sam Rivera", None, "Alphaleo", None, **details)
    spec = structure_spec(1)
    email = compose_email(spec, 1, FIRST_EMAIL_SECTIONS, DEFAULT_LEAD, rep)

    outcome = validators.check_required_sections(email, spec)

    assert outcome.status == CheckStatus.PASSED, outcome.message


def test_a_changed_greeting_still_fails_because_the_first_name_line_is_required() -> None:
    """The greeting holds {first_name}, which is never optional: changed wording still fails."""
    spec = structure_spec(1)
    rep = RepSignature("Sam", None, "A", None)
    email = compose_email(spec, 1, FIRST_EMAIL_SECTIONS, DEFAULT_LEAD, rep)
    changed = replace(email, body=email.body.replace("Hi Priya,", "Hello Priya,"))

    assert validators.check_required_sections(changed, spec).status == CheckStatus.FAILED


def test_line_may_be_dropped_only_for_lines_with_a_droppable_placeholder() -> None:
    """Website and name lines may be dropped; the greeting and plain text lines may not."""
    assert line_may_be_dropped("Website: {company_website}")
    assert line_may_be_dropped("{rep_name}")
    assert not line_may_be_dropped("Hi {first_name},")
    assert not line_may_be_dropped("Would a 15-minute call be useful?")


def test_fill_tokens_drops_a_line_with_an_empty_value() -> None:
    """A line whose placeholder is empty disappears; the others are filled."""
    values = token_values(DEFAULT_LEAD, RepSignature("Sam", None, "Alphaleo", None))

    assert fill_tokens("{rep_name}\nPhone: {rep_phone}", values) == "Sam"


# --- A changed footer is never absorbed by an optional signature line (T-530) ---

OLD_SIGNATURE = "{rep_name}\n{rep_title}\n{company_line}\n{rep_phone}"
OLD_FOOTER = "Alphaleo Technologies. Reply with 'unsubscribe' to opt out."
NEW_FOOTER = "Alphaleo Technologies. To opt out, click Unsubscribe."

SHORT_REP = RepSignature("Sam Rivera", None, "Alphaleo", None)
FULL_REP = RepSignature(
    "Sam Rivera", "Business Development Manager", "Alphaleo", "+1 555 0100", **_DETAILS
)


def _spec(template: str) -> StructureSpec:
    """The first email's structure with the OLD or the NEW default signature and footer text."""
    spec = structure_spec(1)
    if template == "new":
        return spec
    texts = {"signature": OLD_SIGNATURE, "footer": OLD_FOOTER}
    return replace(
        spec,
        sections=tuple(
            replace(sec, content=texts[sec.name]) if sec.name in texts else sec
            for sec in spec.sections
        ),
    )


def _compose(template: str, rep: RepSignature):  # noqa: ANN202 - a DraftedEmail, kept loose
    """The real composer's email for the template and rep, plus the structure it was made with."""
    spec = _spec(template)
    return compose_email(spec, 1, FIRST_EMAIL_SECTIONS, DEFAULT_LEAD, rep), spec


def _with_footer(body: str, footer: str) -> str:
    """The body with its last paragraph (the footer) replaced by `footer`."""
    head, _, _ = body.rpartition("\n\n")
    return f"{head}\n\n{footer}"


TEMPLATES = ["new", "old"]
REPS = {"short": SHORT_REP, "full": FULL_REP}


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("rep_kind", REPS)
def test_each_template_and_signature_length_passes_when_unchanged(
    template: str, rep_kind: str
) -> None:
    """The old and the new default template both pass check 1 with a short and a full signature."""
    email, spec = _compose(template, REPS[rep_kind])

    assert validators.check_required_sections(email, spec).status == CheckStatus.PASSED


@pytest.mark.parametrize("template", TEMPLATES)
@pytest.mark.parametrize("rep_kind", REPS)
@pytest.mark.parametrize(
    "altered",
    [
        "Alphaleo Technologies. Stop.",
        "Alphaleo Technologies.",
        "Somebody Else. To opt out, click Unsubscribe.",
        "Alphaleo Technologies. To opt out, click here.",
        "Alphaleo Technologies. To opt out click Unsubscribe.",
        "Alphaleo Technologies. Reply with 'stay' to opt out.",
    ],
)
def test_a_changed_footer_fails_for_both_templates_and_any_signature_length(
    template: str, rep_kind: str, altered: str
) -> None:
    """Any reworded footer fails "footer" however long the signature above it is (T-530)."""
    email, spec = _compose(template, REPS[rep_kind])
    expected = NEW_FOOTER if template == "new" else OLD_FOOTER
    assert altered != expected
    tampered = replace(email, body=_with_footer(email.body, altered))

    outcome = validators.check_required_sections(tampered, spec)

    assert outcome.status == CheckStatus.FAILED
    assert "footer" in outcome.message


@pytest.mark.parametrize("template", TEMPLATES)
def test_a_missing_footer_fails_even_when_the_signature_is_short(template: str) -> None:
    """With the footer paragraph gone, no optional signature line can stand in for it."""
    email, spec = _compose(template, SHORT_REP)
    head, _, _ = email.body.rpartition("\n\n")

    outcome = validators.check_required_sections(replace(email, body=head), spec)

    assert outcome.status == CheckStatus.FAILED
    assert "footer" in outcome.message


def test_the_exact_old_template_body_passes_the_old_template() -> None:
    """The old-template body "Rep, Alphaleo, blank line, footer" still passes the old template."""
    email, spec = _compose("old", SHORT_REP)
    assert email.body.endswith(f"Sam Rivera\nAlphaleo\n\n{OLD_FOOTER}")

    assert validators.check_required_sections(email, spec).status == CheckStatus.PASSED
