"""Pure validation and wording rules for the company signature details (T-523).

Needed because the website, LinkedIn page, logo, location, tagline and default title end up in
every outgoing email, so each value must be checked before it is stored (company_profile.py)
and again before it is rendered (mail/signature.py). Everything here is pure: no database, no
clock, no network. Links are https only, the LinkedIn link must be on linkedin.com, the logo must
be an image file, and plain-text values may hold no markup, braces or control characters.
"""

from typing import Final
from urllib.parse import urlsplit

# Named limits (CLAUDE.md rule 8). A signature line is short; the caps also keep the email small.
MAX_URL_LENGTH: Final = 500
MAX_LOCATION_LENGTH: Final = 120
MAX_TAGLINE_LENGTH: Final = 160
MAX_TITLE_LENGTH: Final = 100

HTTPS_SCHEME: Final = "https"
LINKEDIN_HOST: Final = "linkedin.com"
# Image types every mail client shows; SVG is left out on purpose (many clients block it).
LOGO_EXTENSIONS: Final = (".png", ".jpg", ".jpeg", ".gif", ".webp")
# Characters that could break out of an HTML attribute or a quoted value, or hide in a URL.
_FORBIDDEN_URL_CHARS: Final = frozenset("<>\"'\\{}")
_FORBIDDEN_TEXT_CHARS: Final = frozenset("<>{}")
# The company named in the second line of the signature (Q-CONTENT-07).
COMPANY_LINE: Final = "Alphaleo"
TITLE_SEPARATOR: Final = " - "

# Fixed messages: they never repeat what the admin typed.
URL_MESSAGE: Final = "must be a web address that starts with https://"
LINKEDIN_MESSAGE: Final = "must be an https://linkedin.com address"
LOGO_MESSAGE: Final = "must be an https:// image address ending in .png, .jpg, .jpeg, .gif or .webp"
TEXT_MESSAGE: Final = "must be plain text without < > { } or control characters"
LENGTH_MESSAGE: Final = "is too long"


class InvalidCompanyValueError(ValueError):
    """A company detail breaks a rule; the message is fixed text that never echoes the value."""


def validate_https_url(raw: str) -> str:
    """Return the trimmed address when it is a safe https URL, or "" when it is empty.

    Rules: scheme https, a host, no user name or password, no spaces or control characters, no
    quote, angle bracket, brace or backslash, and at most MAX_URL_LENGTH characters.

    Raises:
        InvalidCompanyValueError: the value breaks one of the rules (an empty value does not).
    """
    value = raw.strip()
    if not value:
        return ""
    if len(value) > MAX_URL_LENGTH:
        raise InvalidCompanyValueError(LENGTH_MESSAGE)
    if any(
        not char.isprintable() or char.isspace() or char in _FORBIDDEN_URL_CHARS for char in value
    ):
        raise InvalidCompanyValueError(URL_MESSAGE)
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError as error:  # for example an unbalanced "[" or a bad port
        raise InvalidCompanyValueError(URL_MESSAGE) from error
    # "@" in the network part means user info, which can disguise the real host.
    if parts.scheme != HTTPS_SCHEME or not host or "@" in parts.netloc:
        raise InvalidCompanyValueError(URL_MESSAGE)
    return value


def validate_linkedin_url(raw: str) -> str:
    """Return the trimmed address when it is an https URL on linkedin.com, or "" when empty.

    Raises:
        InvalidCompanyValueError: not a safe https URL, or the host is not linkedin.com or one
            of its subdomains (so "evil-linkedin.com" and "linkedin.com.evil.example" fail).
    """
    value = validate_https_url(raw)
    if not value:
        return ""
    host = (urlsplit(value).hostname or "").lower()
    if host != LINKEDIN_HOST and not host.endswith(f".{LINKEDIN_HOST}"):
        raise InvalidCompanyValueError(LINKEDIN_MESSAGE)
    return value


def validate_logo_url(raw: str) -> str:
    """Return the trimmed address when it is an https URL of an image file, or "" when empty.

    The path (not the query string) must end in one of LOGO_EXTENSIONS, case-insensitively.

    Raises:
        InvalidCompanyValueError: not a safe https URL, or the path is not an image file.
    """
    value = validate_https_url(raw)
    if not value:
        return ""
    if not urlsplit(value).path.lower().endswith(LOGO_EXTENSIONS):
        raise InvalidCompanyValueError(LOGO_MESSAGE)
    return value


def validate_plain_text(raw: str, max_length: int) -> str:
    """Return the trimmed plain text, or "" when empty.

    Plain text means no angle brackets (no HTML), no braces (so a value can never look like a
    {placeholder} and be substituted twice) and no control characters such as line breaks.

    Raises:
        InvalidCompanyValueError: the text is too long or holds a forbidden character.
    """
    value = raw.strip()
    if len(value) > max_length:
        raise InvalidCompanyValueError(LENGTH_MESSAGE)
    if any(not char.isprintable() or char in _FORBIDDEN_TEXT_CHARS for char in value):
        raise InvalidCompanyValueError(TEXT_MESSAGE)
    return value


def signature_title_line(title: str | None, company: str = COMPANY_LINE) -> str:
    """The signature's second line: "<title> - <company>", or just "<company>" without a title.

    An empty or blank title never leaves a dangling " - ". The company can be empty too, in
    which case the title stands alone.
    """
    clean_title = " ".join((title or "").split())
    clean_company = " ".join((company or "").split())
    return TITLE_SEPARATOR.join(part for part in (clean_title, clean_company) if part)
