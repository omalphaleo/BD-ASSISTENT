"""How fixed email text is filled, and which of its lines may be dropped (T-525).

Needed because two modules must agree on the same fixed text: the composer fills the placeholders
of the fixed sections (greeting, call to action, signature, footer) and drops a line whose value
is empty (a rep without a phone, a company without a tagline), and the validator's "fixed text
must match" check (check 1) must accept exactly the bodies the composer can produce. Both now take
their rules from here: the placeholder values (`token_values`), the line-by-line fill with its drop
rule (`fill_tokens`) and the set of placeholders whose line may be absent
(`OPTIONAL_LINE_TOKENS` and `line_may_be_dropped`). Pure functions: no database, no clock.
"""

from collections.abc import Mapping

from app.ai.contracts import LeadFacts, RepSignature
from app.ai.lead_cleaning import greeting_name
from app.content.company_rules import signature_title_line
from app.content.defaults import ALLOWED_FIXED_TOKENS, FIRST_NAME_TOKEN, TOKEN_PATTERN

# Every placeholder except the lead's first name stands for a detail the rep or the company may
# not have (phone, title, website, tagline ...). The composer drops the whole line when such a
# value is empty, so the validator must not require that line. The first name is never optional:
# a greeting without it is a defect, not a dropped line.
OPTIONAL_LINE_TOKENS: frozenset[str] = ALLOWED_FIXED_TOKENS - {FIRST_NAME_TOKEN}


def token_values(lead: LeadFacts, rep: RepSignature) -> dict[str, str | None]:
    """The text each fixed-section placeholder stands for (None or empty when unknown)."""
    return {
        # Codes, initials and placeholders become a neutral greeting (T-697).
        FIRST_NAME_TOKEN: greeting_name(lead.first_name),
        "{rep_name}": rep.name,
        "{rep_title}": rep.title,
        # "<title> - <company>", or just the company: an empty title leaves no dangling " - ".
        "{rep_title_line}": signature_title_line(rep.title, rep.company_line),
        "{company_line}": rep.company_line,
        "{rep_phone}": rep.phone,
        "{company_website}": rep.company_website,
        "{company_linkedin}": rep.company_linkedin,
        "{company_location}": rep.company_location,
        "{company_tagline}": rep.company_tagline,
    }


def fill_tokens(content: str, values: Mapping[str, str | None]) -> str:
    """Substitute placeholders line by line, dropping a line whose placeholder has no value."""
    lines: list[str] = []
    for line in content.splitlines():
        rendered = line
        missing = False
        for token, value in values.items():
            if token in rendered:
                if not value:
                    missing = True
                rendered = rendered.replace(token, value or "")
        if not missing:
            lines.append(rendered)
    return "\n".join(lines)


def line_may_be_dropped(line: str) -> bool:
    """True when the line holds a placeholder whose empty value makes the composer drop it."""
    return any(token in OPTIONAL_LINE_TOKENS for token in TOKEN_PATTERN.findall(line))
