"""Code checks of a drafted three-email sequence, used to retry a local model (T-697).

Needed because a small model ignores length and accuracy rules that code can test. engine.py
calls validate_draft() after each draft and sends the messages back as feedback;
campaigns/score_drafts.py scores drafts with the same findings. Pure functions: no database, no
clock, no logging. Word lists cannot prove a draft accurate, so a person still reviews it.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.ai.contracts import LeadFacts

SUBJECT_MAX_CHARS: Final = 60
OPENING_MAX_SENTENCES: Final = 2
RELEVANCE_SENTENCES: Final = 3
RELEVANCE_SENTENCE_MAX_WORDS: Final = 25
# A shorter generated sentence could match the prompt by chance.
PROMPT_COPY_MIN_WORDS: Final = 6
FOLLOW_UP_SECTIONS: Final = ("body", "close")

BANNED_WORDS: Final = (
    r"likely",
    r"streamlin\w*",
    r"seamless(ly)?",
    r"boost\w*",
    r"operational efficiency",
)
CLAIM_PHRASES: Final = (
    "similar firms",
    "similar teams",
    "similar companies",
    "others in",
    "our recent",
    "we've seen",
    "we have seen",
    "i've seen",
    "our clients",
)
REQUEST_PHRASES: Final = ("happy to", "glad to", "let me know", "open to")
# Systems, places and facts a model tends to invent. Allowed only when the input holds them.
CHECKED_TERMS: Final = (
    "erp",
    "sap",
    "oracle",
    "netsuite",
    "hubspot",
    "shopify",
    "zoho",
    "pipedrive",
    "dynamics",
    "quickbooks",
    "xero",
    "slack",
    "excel",
    "spreadsheet",
    "spreadsheets",
    "apac",
    "emea",
    "asia",
    "europe",
    "india",
    "america",
    "regional",
    "region",
    "global",
    "branches",
    "stores",
    "warehouses",
    "offices",
    "headquarters",
    "budget",
)

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_NUMBER = re.compile(r"\d[\d,.]*\d|\d")


@dataclass(frozen=True, slots=True)
class Violation:
    """One broken rule.

    Attributes:
        code: short name of the rule, safe to log.
        step: 1 for the first email, 2 and 3 for the follow-ups.
        message: exact feedback for the model (may quote the draft, so never log it).
        unsupported: the text states something the input does not support.
    """

    code: str
    step: int
    message: str
    unsupported: bool = False


@dataclass(frozen=True, slots=True)
class DraftLimits:
    """Word limits of the AI-written text, taken from the email structures."""

    ai_min: int = 72
    ai_max: int = 112
    follow_up_max: tuple[int, int] = (57, 35)


def word_count(text: str) -> int:
    """Words as split by spaces."""
    return len(text.split())


def sentences(text: str) -> list[str]:
    """The sentences of `text`, split after . ! or ?"""
    return [part.strip() for part in _SENTENCE.split(text.strip()) if part.strip()]


def _normal(text: str) -> str:
    """Lower case, straight apostrophes, single spaces and no punctuation at the ends."""
    return " ".join(text.replace("\u2019", "'").casefold().split()).strip(" .!?\"'")


def _has(pattern: str, text: str) -> bool:
    """True when `pattern` appears as whole words."""
    return re.search(rf"(?<!\w)(?:{pattern})(?!\w)", text) is not None


def _names_company(text: str, company: str | None) -> bool:
    """True when the text names the company, with or without its legal suffix."""
    if not company:
        return True
    name = _normal(company)
    short = re.sub(r"[ ,]+(inc|ltd|llc|limited|corp|pvt ltd|gmbh)\.?$", "", name)
    return short in _normal(text)


def _source_text(lead: LeadFacts, sources: Sequence[str]) -> str:
    """Everything a claim may be traced to."""
    facts = (
        lead.job_title,
        lead.seniority,
        lead.department,
        lead.location,
        lead.company_name,
        lead.industry,
        lead.funding_stage,
        None if lead.employee_count is None else str(lead.employee_count),
        *lead.technologies,
        *sources,
    )
    return _normal(" ".join(fact for fact in facts if fact))


def _claim_violations(step: int, text: str, source: str) -> list[Violation]:
    """Invented phrases, numbers, systems and places in one email."""
    found = [
        Violation("claim_phrase", step, f'never write "{phrase}"', unsupported=True)
        for phrase in CLAIM_PHRASES
        if phrase in text and phrase not in source
    ]
    numbers = set(_NUMBER.findall(source))
    found += [
        Violation("number", step, f'remove the number "{number}"', unsupported=True)
        for number in _NUMBER.findall(text)
        if number not in numbers
    ]
    found += [
        Violation("unsupported_term", step, f'"{term}" is not in the input', unsupported=True)
        for term in CHECKED_TERMS
        if _has(term, text) and not _has(term, source)
    ]
    return found


def _first_email_violations(
    email: Mapping[str, str], lead: LeadFacts, limits: DraftLimits
) -> list[Violation]:
    """Subject, opening and relevance rules."""
    found: list[Violation] = []
    subject = email.get("subject", "")
    if len(subject) > SUBJECT_MAX_CHARS:
        found.append(
            Violation("subject_long", 1, f"subject is over {SUBJECT_MAX_CHARS} characters")
        )
    company = _normal(lead.company_name or "")
    if _normal(subject) in (f"{company} sales visibility", f"sales visibility for {company}"):
        found.append(Violation("subject_generic", 1, "subject is generic, name the role topic"))
    opening, relevance = email.get("opening", ""), email.get("relevance", "")
    if len(sentences(opening)) > OPENING_MAX_SENTENCES:
        found.append(Violation("opening_sentences", 1, "opening has more than 2 sentences"))
    if not _names_company(opening, lead.company_name):
        found.append(Violation("opening_company", 1, "opening must name the company"))
    # The proof point is part of the same word limit when it is present.
    words = word_count(f"{opening} {relevance} {email.get('proof_point', '')}")
    if not limits.ai_min <= words <= limits.ai_max:
        found.append(
            Violation(
                "first_length",
                1,
                f"opening and relevance are {words} words, "
                f"write {limits.ai_min} to {limits.ai_max}",
            )
        )
    parts = sentences(relevance)
    if len(parts) != RELEVANCE_SENTENCES:
        found.append(
            Violation("relevance_sentences", 1, f"relevance has {len(parts)} sentences, write 3")
        )
    found += [
        Violation(
            "sentence_long",
            1,
            f"relevance sentence {index} is {word_count(part)} words, maximum "
            f"{RELEVANCE_SENTENCE_MAX_WORDS}",
        )
        for index, part in enumerate(parts, start=1)
        if word_count(part) > RELEVANCE_SENTENCE_MAX_WORDS
    ]
    return found


def _follow_up_violations(
    step: int, text: str, lead: LeadFacts, maximum: int, first_sentences: set[str]
) -> list[Violation]:
    """Length, company name, no request and nothing repeated."""
    name = f"follow_up_{step - 1}"
    found: list[Violation] = []
    if word_count(text) > maximum:
        found.append(
            Violation(
                "follow_up_long",
                step,
                f"{name} is {word_count(text)} words, maximum {maximum}",
            )
        )
    if not _names_company(text, lead.company_name):
        found.append(Violation("follow_up_company", step, f"{name} must name the company"))
    if "?" in text or any(phrase in _normal(text) for phrase in REQUEST_PHRASES):
        found.append(Violation("follow_up_request", step, f"{name} must not ask or request"))
    if any(_normal(part) in first_sentences for part in sentences(text)):
        found.append(Violation("follow_up_repeat", step, f"{name} repeats the first email"))
    return found


def validate_draft(
    draft: Sequence[Mapping[str, str]],
    lead: LeadFacts,
    *,
    limits: DraftLimits = DraftLimits(),  # noqa: B008 - frozen, so one shared default is safe
    system_prompt: str = "",
    sources: Sequence[str] = (),
) -> list[Violation]:
    """Check the AI-written sections of a three-email sequence.

    Args:
        draft: section name to text for each of the three emails, in step order.
        lead: the cleaned lead facts; `first_name` is empty when the greeting is neutral.
        limits: word limits of the AI-written text.
        system_prompt: sentences copied from it are reported.
        sources: other allowed input, such as knowledge items and the company description.

    Returns:
        Every broken rule, in email order; empty when the draft passes.
    """
    emails = list(draft)
    source = _source_text(lead, sources)
    prompt = _normal(system_prompt)
    found = _first_email_violations(emails[0], lead, limits)
    first_sentences = {_normal(part) for value in emails[0].values() for part in sentences(value)}
    for step, email in enumerate(emails, start=1):
        written = " ".join(email.values())
        text = _normal(written)
        if step > 1:
            body = " ".join(email.get(name, "") for name in FOLLOW_UP_SECTIONS).strip()
            found += _follow_up_violations(
                step, body, lead, limits.follow_up_max[step - 2], first_sentences
            )
        found += [
            Violation("banned_word", step, f'do not use "{match.group(0)}"')
            for word in BANNED_WORDS
            if (match := re.search(rf"(?<!\w)(?:{word})(?!\w)", text))
        ]
        found += _claim_violations(step, text, source)
        if lead.first_name and _has(re.escape(lead.first_name.casefold()), text):
            found.append(Violation("third_person", step, 'address the reader as "you", no name'))
        if prompt and any(
            word_count(part) >= PROMPT_COPY_MIN_WORDS and _normal(part) in prompt
            for value in email.values()
            for part in sentences(value)
        ):
            found.append(Violation("copied_prompt", step, "do not copy sentences from the rules"))
    return found
