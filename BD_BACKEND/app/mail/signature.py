"""Build the email signature in HTML and plain text from one list of lines (T-523).

Needed so a prospect sees the company signature (logo, name, title, website, LinkedIn, location,
tagline) while the plain-text twin says exactly the same: both are produced by build_signature()
from the same ordered lines, so they cannot drift. mail/rendering.py swaps it in for the signature
paragraph of the stored draft body. Pure functions: no database, no clock, no network, and the
logo is only an <img src>; nothing is fetched here. Every value is HTML-escaped, and every link or
image address is re-checked with the company rules, so a bad stored value is simply left out.
"""

import html
from collections.abc import Callable
from dataclasses import dataclass

from app.content import company_rules as rules

LOGO_ALT_TEXT = "Alphaleo"
LOGO_WIDTH_PX = 96
LOGO_CELL_WIDTH_PX = 110
# System fonts only, inline styles only: nothing is loaded from outside the email.
_FONT_STACK = "-apple-system,'Segoe UI',Roboto,Arial,Helvetica,sans-serif"
_TEXT_STYLE = f"font-family:{_FONT_STACK};font-size:14px;line-height:1.5;color:#111827"
_TAGLINE_STYLE = (
    f"margin:8px 0 0 0;font-family:{_FONT_STACK};font-size:12px;line-height:1.5;color:#6b7280"
)
_LINK_STYLE = "color:#1d4ed8;text-decoration:none"
_LINKEDIN_TRAILING_PATH = "/home"


@dataclass(frozen=True, slots=True)
class SignatureData:
    """Plain values of one email's signature. Empty text or an empty address leaves it out.

    Attributes:
        rep_name: The sending rep's name (printed in bold; also how the renderer finds the
            signature paragraph of the stored body).
        title_line: The bold second line, for example "Business Development Manager - Alphaleo".
        website: https address of the company site.
        linkedin_url: https address of the company's LinkedIn page.
        location: Plain text location.
        tagline: Plain text tagline, shown in quotes under the signature.
        logo_url: https address of the logo image (HTML only; the text version has no logo).
    """

    rep_name: str
    title_line: str
    website: str = ""
    linkedin_url: str = ""
    location: str = ""
    tagline: str = ""
    logo_url: str = ""


@dataclass(frozen=True, slots=True)
class RenderedSignature:
    """The same signature as an HTML block and as plain text."""

    html: str
    text: str


@dataclass(frozen=True, slots=True)
class _Line:
    """One detail line: optional bold flag, a label, the visible text and an optional link."""

    text: str
    label: str = ""
    link: str = ""
    bold: bool = False
    # Plain text prints the full address where the HTML shows a short link text.
    plain_text: str = ""


def _one_line(value: str) -> str:
    """Collapse whitespace so a value can never add a line break to the signature."""
    return " ".join(value.split())


def _safe(validator: Callable[[str], str], value: str) -> str:
    """The value when the company rule accepts it, else "" (an unsafe address is left out)."""
    try:
        return validator(value)
    except rules.InvalidCompanyValueError:
        return ""


def _short_address(url: str, *, drop_home: bool = False) -> str:
    """The visible text of a link: host without "www." plus the path, no trailing slash.

    "https://alphaleo.tech/" gives "alphaleo.tech"; with drop_home, the LinkedIn page
    "https://www.linkedin.com/company/alphaleo/home/" gives "linkedin.com/company/alphaleo".
    Plain string handling on purpose: the M5 guard bans every urllib import under app/mail. The
    address was already validated as https, so the scheme prefix is always `https://`.
    """
    rest = url[len(rules.HTTPS_SCHEME) + len("://") :]
    rest = rest.split("#", 1)[0].split("?", 1)[0]
    host, _, path = rest.partition("/")
    host = host.lower().removeprefix("www.")
    path = path.rstrip("/")
    if drop_home:
        path = path.removesuffix(_LINKEDIN_TRAILING_PATH).rstrip("/")
    return f"{host}/{path}" if path else host


def _lines(data: SignatureData) -> list[_Line]:
    """The ordered detail lines, built once for both the HTML and the text version."""
    website = _safe(rules.validate_https_url, data.website)
    linkedin = _safe(rules.validate_linkedin_url, data.linkedin_url)
    lines = [_Line(_one_line(data.rep_name), bold=True)]
    if _one_line(data.title_line):
        lines.append(_Line(_one_line(data.title_line), bold=True))
    if website:
        lines.append(
            _Line(_short_address(website), label="Website: ", link=website, plain_text=website)
        )
    if linkedin:
        lines.append(
            _Line(
                _short_address(linkedin, drop_home=True),
                label="LinkedIn: ",
                link=linkedin,
                plain_text=linkedin,
            )
        )
    if _one_line(data.location):
        lines.append(_Line(_one_line(data.location)))
    return lines


def _escape(value: str) -> str:
    """HTML-escape a value for both text and attribute use (quotes included)."""
    return html.escape(value, quote=True)


def _html_line(line: _Line) -> str:
    """One detail line as a <div>; a linked line shows its label, then the address as a link."""
    weight = "font-weight:bold;" if line.bold else ""
    if line.link:
        body = (
            f'{_escape(line.label)}<a href="{_escape(line.link)}" style="{_LINK_STYLE}">'
            f"{_escape(line.text)}</a>"
        )
    else:
        body = _escape(line.text)
    return f'<div style="margin:0;{weight}">{body}</div>'


def build_signature(data: SignatureData) -> RenderedSignature:
    """Build the HTML block and the plain text of one signature from the same lines.

    HTML: a two-cell table (logo on the left when a valid https logo address is given, the
    details on the right) followed by the quoted tagline. Text: one item per line with full
    addresses, no logo.
    """
    lines = _lines(data)
    logo = _safe(rules.validate_logo_url, data.logo_url)
    tagline = _one_line(data.tagline)

    cells: list[str] = []
    if logo:
        cells.append(
            f'<td width="{LOGO_CELL_WIDTH_PX}" valign="top" '
            f'style="width:{LOGO_CELL_WIDTH_PX}px;padding:0 14px 0 0;vertical-align:top">'
            f'<img src="{_escape(logo)}" alt="{_escape(LOGO_ALT_TEXT)}" width="{LOGO_WIDTH_PX}" '
            f'border="0" style="display:block;border:0;width:{LOGO_WIDTH_PX}px;height:auto">'
            "</td>"
        )
    details = "".join(_html_line(line) for line in lines)
    cells.append(f'<td valign="top" style="vertical-align:top;{_TEXT_STYLE}">{details}</td>')
    table = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'style="border-collapse:collapse;margin:0">'
        f"<tr>{''.join(cells)}</tr></table>"
    )
    tagline_html = (
        f'<p style="{_TAGLINE_STYLE}">&quot;{_escape(tagline)}&quot;</p>' if tagline else ""
    )

    text_lines = [line.label + (line.plain_text or line.text) for line in lines]
    if tagline:
        text_lines.append(f'"{tagline}"')
    return RenderedSignature(
        html=f'<div style="margin:0 0 14px 0">{table}{tagline_html}</div>',
        text="\n".join(text_lines),
    )
