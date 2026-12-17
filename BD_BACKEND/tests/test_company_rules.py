"""Tests of the pure company-detail rules: URL validators, plain text and the title line (T-523).

Needed because the website, LinkedIn page and logo end up as links and an image in every email:
an http, javascript: or data: address, a look-alike LinkedIn host or markup in a text value must
never be accepted. No database; all values are synthetic.
"""

import pytest

from app.content.company_rules import (
    MAX_TITLE_LENGTH,
    MAX_URL_LENGTH,
    InvalidCompanyValueError,
    signature_title_line,
    validate_https_url,
    validate_linkedin_url,
    validate_logo_url,
    validate_plain_text,
)


def test_https_url_is_accepted_and_trimmed() -> None:
    """A plain https address passes and surrounding spaces are removed."""
    assert validate_https_url("  https://alphaleo.tech/  ") == "https://alphaleo.tech/"


def test_empty_values_are_allowed_and_become_empty_text() -> None:
    """An empty or blank value is valid for every rule: the line or logo is just left out."""
    for validator in (validate_https_url, validate_linkedin_url, validate_logo_url):
        assert validator("") == ""
        assert validator("   ") == ""
    assert validate_plain_text("  ", 50) == ""


@pytest.mark.parametrize(
    "value",
    [
        "http://alphaleo.tech/",  # not https
        "javascript:alert(1)",
        "data:text/html;base64,AAAA",
        "//alphaleo.tech/",  # no scheme
        "alphaleo.tech",
        "https://",  # no host
        "https://user:pass@alphaleo.tech/",  # user info can disguise the host
        "https://alphaleo.tech@evil.example/",
        "https://alpha leo.tech/",  # a space
        "https://alphaleo.tech/\nx",  # a control character
        'https://alphaleo.tech/"onload="x',  # a quote could leave an attribute
        "https://alphaleo.tech/<b>",
        "https://alphaleo.tech/{x}",
        "https://[::1/",  # unbalanced bracket makes the parser raise
    ],
)
def test_unsafe_https_urls_are_rejected(value: str) -> None:
    """http, script and data addresses, user info, spaces, quotes and brackets are refused."""
    with pytest.raises(InvalidCompanyValueError):
        validate_https_url(value)


def test_url_longer_than_the_cap_is_rejected() -> None:
    """An address over MAX_URL_LENGTH characters is refused with the length message."""
    too_long = "https://alphaleo.tech/" + "a" * MAX_URL_LENGTH
    with pytest.raises(InvalidCompanyValueError):
        validate_https_url(too_long)


def test_error_messages_never_repeat_the_value() -> None:
    """The fixed message does not echo what the admin typed (it could be a secret or markup)."""
    with pytest.raises(InvalidCompanyValueError) as error:
        validate_https_url("http://secret-marker.example/")
    assert "secret-marker" not in str(error.value)


@pytest.mark.parametrize(
    "value",
    [
        "https://www.linkedin.com/company/alphaleo/home/",
        "https://linkedin.com/company/alphaleo",
        "https://in.linkedin.com/company/alphaleo",
        "https://WWW.LinkedIn.com/company/alphaleo",
    ],
)
def test_linkedin_hosts_are_accepted(value: str) -> None:
    """linkedin.com and its subdomains pass, whatever the letter case."""
    assert validate_linkedin_url(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "https://evil-linkedin.com/company/alphaleo",
        "https://linkedin.com.evil.example/company/alphaleo",
        "https://example.com/linkedin.com",
        "http://www.linkedin.com/company/alphaleo",
    ],
)
def test_wrong_linkedin_hosts_are_rejected(value: str) -> None:
    """A look-alike host, a LinkedIn name only in the path or plain http is refused."""
    with pytest.raises(InvalidCompanyValueError):
        validate_linkedin_url(value)


@pytest.mark.parametrize(
    "value",
    [
        "https://alphaleo.tech/logo.png",
        "https://alphaleo.tech/a/logo.JPG",
        "https://alphaleo.tech/logo.jpeg?v=2&w=220",
        "https://alphaleo.tech/logo.gif",
        "https://alphaleo.tech/logo.webp",
    ],
)
def test_logo_image_extensions_are_accepted(value: str) -> None:
    """The five image types pass, in any case, with or without a query string."""
    assert validate_logo_url(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "https://alphaleo.tech/logo.svg",
        "https://alphaleo.tech/logo",
        "https://alphaleo.tech/page.html?file=logo.png",  # the extension is in the query only
        "http://alphaleo.tech/logo.png",
    ],
)
def test_non_image_logo_addresses_are_rejected(value: str) -> None:
    """A path that is not an image file, or an http address, is refused as a logo."""
    with pytest.raises(InvalidCompanyValueError):
        validate_logo_url(value)


def test_plain_text_is_trimmed_and_kept() -> None:
    """Ordinary text, including non-ASCII letters, passes after trimming."""
    assert validate_plain_text("  Hyderabad, Telangana ", 50) == "Hyderabad, Telangana"
    assert validate_plain_text("Café España", 50) == "Café España"


@pytest.mark.parametrize(
    "value", ["<b>Hi</b>", "a > b", "{rep_name}", "line one\nline two", "tab\there", "bell\x07"]
)
def test_markup_braces_and_control_characters_are_rejected_in_text(value: str) -> None:
    """Angle brackets, braces (placeholder look-alikes) and control characters are refused."""
    with pytest.raises(InvalidCompanyValueError):
        validate_plain_text(value, 50)


def test_plain_text_over_its_cap_is_rejected() -> None:
    """Text longer than the given maximum is refused; exactly the maximum is fine."""
    assert validate_plain_text("a" * MAX_TITLE_LENGTH, MAX_TITLE_LENGTH)
    with pytest.raises(InvalidCompanyValueError):
        validate_plain_text("a" * (MAX_TITLE_LENGTH + 1), MAX_TITLE_LENGTH)


def test_title_line_joins_title_and_company() -> None:
    """With a title the line is "<title> - <company>"."""
    assert (
        signature_title_line("Business Development Manager", "Alphaleo")
        == "Business Development Manager - Alphaleo"
    )


@pytest.mark.parametrize("title", [None, "", "   "])
def test_title_line_without_a_title_is_just_the_company(title: str | None) -> None:
    """An empty or blank title leaves only the company, with no dangling " - "."""
    assert signature_title_line(title, "Alphaleo") == "Alphaleo"


def test_title_line_collapses_inner_whitespace() -> None:
    """Extra spaces or line breaks inside the title or company never reach the line."""
    assert signature_title_line("Head  of\nSales", " Alphaleo ") == "Head of Sales - Alphaleo"
