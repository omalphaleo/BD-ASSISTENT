"""Tests for the composer in app/ai/composer.py (M4-A4).

Needed because the fixed sections (greeting, call to action, signature, footer) must come only
from the app, and a crafted edit that names a fixed section must be refused (D-112, Q-CONTENT-11).
The default structures from app.content.defaults stand in for the database, so no database is
needed; one test proves the composer renders exactly what the validators' test renderer does, so a
composed email passes check 1 and the other checks. Synthetic data only.
"""

import pytest
from factories.ai import (
    CLEAN_AI_SECTIONS,
    CLEAN_SUBJECT,
    DEFAULT_LEAD,
    DEFAULT_REP,
    make_email,
    render_body,
    structure_spec,
)

from app.ai.composer import compose_email, fixed_word_count
from app.ai.contracts import RepSignature


def _first_email_sections() -> dict[str, str]:
    """Clean AI sections of the first email, including its subject."""
    return {"subject": CLEAN_SUBJECT, **CLEAN_AI_SECTIONS[1]}


def test_composed_first_email_equals_the_reference_render() -> None:
    """The composer's body for each step matches the reference renderer the validators use."""
    first = compose_email(structure_spec(1), 1, _first_email_sections(), DEFAULT_LEAD, DEFAULT_REP)
    second = compose_email(structure_spec(2), 2, CLEAN_AI_SECTIONS[2], DEFAULT_LEAD, DEFAULT_REP)
    third = compose_email(structure_spec(3), 3, CLEAN_AI_SECTIONS[3], DEFAULT_LEAD, DEFAULT_REP)

    assert first.body == make_email(1).body
    assert second.body == make_email(2).body
    assert third.body == make_email(3).body


def test_fixed_sections_are_filled_with_the_lead_and_rep() -> None:
    """The greeting uses the lead's first name and the signature uses the rep's details."""
    email = compose_email(structure_spec(1), 1, _first_email_sections(), DEFAULT_LEAD, DEFAULT_REP)

    assert email.body.startswith("Hi Priya,")
    assert "Sam Rivera" in email.body
    assert "Account Executive" in email.body
    assert "Account Executive - Alphaleo Technologies" in email.body  # {rep_title_line}
    assert "unsubscribe" in email.body.lower()


def test_signature_company_lines_are_filled_from_the_rep_details() -> None:
    """Website, LinkedIn, location and the quoted tagline come from the rep's company details."""
    rep = RepSignature(
        name="Sam Rivera",
        title="Account Executive",
        company_line="Alphaleo",
        phone=None,
        company_website="https://alphaleo.tech/",
        company_linkedin="https://www.linkedin.com/company/alphaleo/home/",
        company_location="Hyderabad, Telangana",
        company_tagline="Simple CRM",
    )

    email = compose_email(structure_spec(1), 1, _first_email_sections(), DEFAULT_LEAD, rep)

    assert "Website: https://alphaleo.tech/" in email.body
    assert "LinkedIn: https://www.linkedin.com/company/alphaleo/home/" in email.body
    assert "Hyderabad, Telangana" in email.body
    assert '"Simple CRM"' in email.body


def test_signature_line_is_dropped_when_the_rep_has_no_phone() -> None:
    """A missing phone drops its signature line instead of leaving a blank or a raw token."""
    rep = RepSignature(name="Sam Rivera", title=None, company_line="Alphaleo", phone=None)

    email = compose_email(structure_spec(1), 1, _first_email_sections(), DEFAULT_LEAD, rep)

    assert "{" not in email.body
    assert "Account Executive" not in email.body
    assert "\n\n\n" not in email.body


def test_ai_text_is_inserted_as_is_and_never_token_substituted() -> None:
    """Only fixed text is substituted: a token written by the AI stays visible for validator 3."""
    sections = _first_email_sections()
    sections["opening"] = "Hello {first_name}, a quick note."

    email = compose_email(structure_spec(1), 1, sections, DEFAULT_LEAD, DEFAULT_REP)

    assert "Hello {first_name}, a quick note." in email.body


@pytest.mark.parametrize(
    ("step", "section"),
    [(1, "greeting"), (1, "call_to_action"), (1, "signature"), (1, "footer"), (2, "footer")],
)
def test_naming_a_fixed_section_is_refused(step: int, section: str) -> None:
    """A crafted request that supplies a fixed section raises ValueError, whatever its text."""
    sections = {**(_first_email_sections() if step == 1 else CLEAN_AI_SECTIONS[step])}
    sections[section] = "Totally different text"

    with pytest.raises(ValueError, match=section):
        compose_email(structure_spec(step), step, sections, DEFAULT_LEAD, DEFAULT_REP)


def test_an_unknown_section_name_is_refused() -> None:
    """A section the structure does not have is refused, not silently dropped."""
    with pytest.raises(ValueError, match="made_up"):
        compose_email(
            structure_spec(2), 2, {"body": "text", "made_up": "x"}, DEFAULT_LEAD, DEFAULT_REP
        )


def test_subject_is_one_line_mirrored_in_the_ai_sections() -> None:
    """A subject with line breaks is collapsed to one line, so it cannot inject a header."""
    sections = _first_email_sections()
    sections["subject"] = "  Hello\r\nBcc: someone  there "

    email = compose_email(structure_spec(1), 1, sections, DEFAULT_LEAD, DEFAULT_REP)

    assert email.subject == "Hello Bcc: someone there"
    assert email.ai_sections["subject"] == email.subject
    assert "\n" not in email.subject


def test_follow_ups_have_an_empty_subject() -> None:
    """Follow-ups reply in the first email's thread, so their subject is empty (decision 6)."""
    assert (
        compose_email(structure_spec(2), 2, CLEAN_AI_SECTIONS[2], DEFAULT_LEAD, DEFAULT_REP).subject
        == ""
    )
    assert (
        compose_email(structure_spec(3), 3, CLEAN_AI_SECTIONS[3], DEFAULT_LEAD, DEFAULT_REP).subject
        == ""
    )


def test_an_empty_optional_section_is_left_out() -> None:
    """An optional proof point that is blank adds no empty block to the body."""
    sections = _first_email_sections()
    sections["proof_point"] = "   "

    email = compose_email(structure_spec(1), 1, sections, DEFAULT_LEAD, DEFAULT_REP)

    assert email.body == render_body(1, CLEAN_AI_SECTIONS[1])


def test_fixed_word_count_counts_only_the_fixed_parts_before_the_signature() -> None:
    """The fixed word count is the greeting and call to action: no signature, no footer (T-523)."""
    empty = compose_email(structure_spec(1), 1, {}, DEFAULT_LEAD, DEFAULT_REP)

    count = fixed_word_count(structure_spec(1), DEFAULT_LEAD, DEFAULT_REP)

    assert count == len("Hi Priya,\n\nWould a 15-minute call be useful?".split())
    assert 0 < count < len(empty.body.split())
