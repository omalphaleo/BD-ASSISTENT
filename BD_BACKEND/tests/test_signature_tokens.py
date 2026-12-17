"""Tests of the signature placeholders: validation and how the composer fills them (T-523).

Needed because an admin edits the signature template and every placeholder must be known (an
unknown one would reach the prospect as text), the new default template must drop empty lines
(including the quote marks of an empty tagline) and the title line must never carry a dangling
" - ". The default structures stand in for the database; no database is used.
"""

import pytest
from factories.ai import CLEAN_AI_SECTIONS, CLEAN_SUBJECT, DEFAULT_LEAD, structure_spec

from app.ai.composer import compose_email
from app.ai.contracts import RepSignature
from app.content.defaults import ALLOWED_FIXED_TOKENS, DEFAULT_STRUCTURES, TOKEN_PATTERN
from app.content.models import SectionKind
from app.content.structures import validate_fixed_text
from app.content.versions import ConfigValidationError

NEW_TOKENS = {
    "{rep_title_line}",
    "{company_website}",
    "{company_linkedin}",
    "{company_location}",
    "{company_tagline}",
}
FULL_REP = RepSignature(
    name="Sam Rivera",
    title="Business Development Manager",
    company_line="Alphaleo",
    phone=None,
    company_website="https://alphaleo.tech/",
    company_linkedin="https://www.linkedin.com/company/alphaleo/home/",
    company_location="Hyderabad, Telangana",
    company_tagline="Salesforce, done right",
)


def _body(rep: RepSignature) -> str:
    """The first email's composed body for the given rep, with clean AI text."""
    sections = {"subject": CLEAN_SUBJECT, **CLEAN_AI_SECTIONS[1]}
    return compose_email(structure_spec(1), 1, sections, DEFAULT_LEAD, rep).body


def _signature_paragraph(body: str) -> str:
    """The paragraph before the footer (the last paragraph)."""
    return body.split("\n\n")[-2]


def test_new_tokens_are_allowed_and_there_is_no_logo_token() -> None:
    """The four company tokens and the title line are allowed; the logo has no token."""
    assert NEW_TOKENS <= ALLOWED_FIXED_TOKENS
    assert not any("logo" in token for token in ALLOWED_FIXED_TOKENS)


@pytest.mark.parametrize("token", sorted(NEW_TOKENS | {"{rep_name}", "{rep_phone}"}))
def test_a_known_token_is_accepted_in_a_signature_text(token: str) -> None:
    """Saving a signature that uses a known placeholder passes validation."""
    validate_fixed_text("signature", f"Line {token}")


@pytest.mark.parametrize(
    "text", ["{company_logo_url}", "{company_logo}", "{unknown}", "{company_website", "Hi }"]
)
def test_unknown_tokens_and_stray_braces_are_rejected(text: str) -> None:
    """The logo token, any unknown name and a stray brace are refused when an admin saves."""
    with pytest.raises(ConfigValidationError):
        validate_fixed_text("signature", text)


def test_every_default_fixed_section_uses_only_allowed_tokens() -> None:
    """The built-in defaults, including the new signature, hold only allowed placeholders."""
    for structure in DEFAULT_STRUCTURES:
        for section in structure.sections:
            if section.kind is SectionKind.FIXED:
                assert set(TOKEN_PATTERN.findall(section.content)) <= ALLOWED_FIXED_TOKENS


def test_default_signature_template_lists_the_agreed_lines() -> None:
    """The new default signature has name, title line, website, LinkedIn, location, tagline."""
    signature = next(s for s in structure_spec(1).sections if s.name == "signature")

    assert signature.content.splitlines() == [
        "{rep_name}",
        "{rep_title_line}",
        "Website: {company_website}",
        "LinkedIn: {company_linkedin}",
        "{company_location}",
        '"{company_tagline}"',
    ]


def test_full_signature_is_filled_line_by_line() -> None:
    """With every value present the stored body ends with the six agreed lines, then the footer."""
    body = _body(FULL_REP)

    assert _signature_paragraph(body).splitlines() == [
        "Sam Rivera",
        "Business Development Manager - Alphaleo",
        "Website: https://alphaleo.tech/",
        "LinkedIn: https://www.linkedin.com/company/alphaleo/home/",
        "Hyderabad, Telangana",
        '"Salesforce, done right"',
    ]
    assert body.split("\n\n")[-1].lower().count("unsubscribe") == 1


def test_empty_title_leaves_only_the_company_without_a_dash() -> None:
    """No default title: the second line is just "Alphaleo", never "Alphaleo" with " - "."""
    rep = RepSignature(name="Sam Rivera", title=None, company_line="Alphaleo", phone=None)

    lines = _signature_paragraph(_body(rep)).splitlines()

    assert lines == ["Sam Rivera", "Alphaleo"]


def test_empty_tagline_drops_the_whole_quoted_line() -> None:
    """An empty tagline removes the line, so no pair of quote marks is left alone."""
    rep = RepSignature(
        name="Sam Rivera",
        title="Head of Sales",
        company_line="Alphaleo",
        phone=None,
        company_website="https://alphaleo.tech/",
        company_tagline="",
    )

    body = _body(rep)

    assert '""' not in body
    assert not any(line.strip() == '"' for line in body.splitlines())
    assert _signature_paragraph(body).splitlines() == [
        "Sam Rivera",
        "Head of Sales - Alphaleo",
        "Website: https://alphaleo.tech/",
    ]


def test_no_company_details_leaves_no_label_and_no_raw_token() -> None:
    """Without website or LinkedIn the "Website:" and "LinkedIn:" labels go too; no "{" remains."""
    rep = RepSignature(name="Sam Rivera", title=None, company_line="Alphaleo", phone=None)

    body = _body(rep)

    assert "Website" not in body and "LinkedIn" not in body
    assert "{" not in body and "}" not in body
    assert "\n\n\n" not in body
