"""Clean raw CRM values before they reach a prompt or a greeting (T-697).

Needed because imported titles, names and company names carry codes and placeholders that the
model copies into emails. payloads.py, composer.py, validators.py and draft_rules.py use these
pure functions; stored lead data is never changed (D-008).
"""

import enum
import re
from dataclasses import replace
from typing import Final

from app.ai.contracts import LeadFacts

# "Hi there," is used when the stored first name cannot be trusted.
NEUTRAL_GREETING_NAME: Final = "there"
MIN_FIRST_NAME_LETTERS: Final = 3
PLACEHOLDER_NAMES: Final = frozenset(
    {"crm", "n/a", "none", "null", "test", "unknown", "admin", "info", "sir", "madam", "mrs"}
)
REGION_CODES: Final = frozenset(
    {"AP", "APAC", "EMEA", "EU", "IN", "LATAM", "MEA", "NA", "UK", "US", "ANZ", "SEA"}
)
# Capitalised words of up to three letters are kept as they are; longer acronyms are listed.
SHORT_ACRONYM_LETTERS: Final = 3
KNOWN_ACRONYMS: Final = frozenset({"ASDA", "CBRE", "HDFC", "HSBC", "ICICI", "KPMG"})


class RoleFamily(enum.StrEnum):
    """The kind of job a lead has; decides the one angle an email may take."""

    SALES = "sales"
    MARKETING = "marketing"
    BUSINESS_DEVELOPMENT = "business development"
    OPERATIONS = "operations"
    SERVICE_DELIVERY = "service delivery"
    CUSTOMER_SUCCESS = "customer success"
    FINANCE = "finance"
    IT = "IT"
    GENERAL_MANAGEMENT = "general management"


ROLE_ANGLES: Final = {
    RoleFamily.SALES: "follow-ups and pipeline visibility",
    RoleFamily.MARKETING: "lead handoff to sales",
    RoleFamily.BUSINESS_DEVELOPMENT: "tracking new opportunities",
    RoleFamily.OPERATIONS: "handoffs between teams",
    RoleFamily.SERVICE_DELIVERY: "project and request tracking",
    RoleFamily.CUSTOMER_SUCCESS: "one customer history and case follow-up",
    RoleFamily.FINANCE: "quote-to-invoice visibility",
    RoleFamily.IT: "integrations and support load",
    RoleFamily.GENERAL_MANAGEMENT: "one shared view across teams",
}

# Checked in this order, so the more specific family wins ("Sales Operations" is operations).
_ROLE_PATTERNS: Final = (
    (RoleFamily.CUSTOMER_SUCCESS, r"customer (success|service|support|experience)|client success"),
    (RoleFamily.SERVICE_DELIVERY, r"delivery|project|programme|program manager|professional serv"),
    (RoleFamily.BUSINESS_DEVELOPMENT, r"business development|\bbd\b|partnership|alliance"),
    (RoleFamily.FINANCE, r"financ|account(s|ing|ant)|\bcfo\b|controller|treasur"),
    (RoleFamily.IT, r"\bit\b|information tech|\bcio\b|\bcto\b|engineer|developer|systems|data"),
    (RoleFamily.MARKETING, r"marketing|\bcmo\b|brand|demand gen"),
    (RoleFamily.OPERATIONS, r"operation|\bcoo\b|supply|logistic|procurement"),
    (RoleFamily.SALES, r"sales|revenue|\bcro\b|account (executive|manager)"),
)


def clean_title(title: str | None) -> str | None:
    """A readable job title: "CxO_General_Manager_AP" becomes "General Manager".

    A trailing region code is dropped only from underscore-coded values, so "Head of IT" or
    "VP Sales US" written by a person stay as they are. It is never expanded into a region.
    """
    if not title or not title.strip():
        return None
    text = title.strip()
    if "_" in text:
        words = [word for word in text.split("_") if word]
        while len(words) > 1 and words[-1].upper() in REGION_CODES:
            words.pop()
        if len(words) > 1 and words[0].casefold() == "cxo":
            words.pop(0)
        text = " ".join(words)
    return " ".join(text.split()) or None


def clean_first_name(name: str | None) -> str | None:
    """The first name when it can be used in a greeting, else None."""
    text = " ".join((name or "").split())
    if sum(char.isalpha() for char in text) < MIN_FIRST_NAME_LETTERS:
        return None
    if text.casefold().strip(". ") in PLACEHOLDER_NAMES:
        return None
    return text.title() if text.isupper() else text


def greeting_name(name: str | None) -> str:
    """What follows "Hi" in the greeting."""
    return clean_first_name(name) or NEUTRAL_GREETING_NAME


def display_company(name: str | None) -> str | None:
    """Fix an all-capitals company name, keeping short and known acronyms."""
    if not name or not name.strip():
        return None
    text = " ".join(name.split())
    if not text.isupper():
        return text
    return " ".join(
        word
        if len(word.strip(".,&()")) <= SHORT_ACRONYM_LETTERS or word in KNOWN_ACRONYMS
        else word.capitalize()
        for word in text.split()
    )


def role_family(title: str | None, department: str | None) -> RoleFamily:
    """The family from the title, then the department; general management when neither fits."""
    for text in (clean_title(title), department):
        lowered = (text or "").replace("_", " ").casefold()
        for family, pattern in _ROLE_PATTERNS:
            if re.search(pattern, lowered):
                return family
    return RoleFamily.GENERAL_MANAGEMENT


def clean_lead(lead: LeadFacts) -> LeadFacts:
    """A copy of `lead` safe to show the model; an unusable first name becomes empty."""
    return replace(
        lead,
        first_name=clean_first_name(lead.first_name) or "",
        job_title=clean_title(lead.job_title),
        company_name=display_company(lead.company_name),
    )
