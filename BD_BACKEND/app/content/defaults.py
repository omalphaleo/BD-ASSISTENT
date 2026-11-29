"""Built-in default voice, profiles and email structures, kept in code (M4-A2).

Needed because "restore defaults" (D-112) and the seed script must both return to the same
values, so they live here once instead of being frozen inside a migration. Only wording that the
approved documents give is filled in (D-084, D-085, D-038, Q-CONTENT-07); the company description
and every profile's guidance text stay empty until an admin writes them (M4-A2 decision 2), so
the AI never works from text nobody approved. seed_defaults.py loads these values and
voice_profiles.py and structures.py read them when an admin restores a default.
"""

import re
from dataclasses import dataclass

from app.content.models import (
    EmailStructureStep,
    IndustryProfileKey,
    SectionKind,
    SizeProfileKey,
)

# --- Placeholders the composer (M4-A4) substitutes into fixed sections ---

# The only {tokens} a fixed section may contain. They mirror the lead's first name and the
# RepSignature fields of app.ai.contracts; any other brace text would reach the prospect as a
# leftover placeholder (validator 3), so structures.py rejects it when an admin saves.
FIRST_NAME_TOKEN = "{first_name}"
ALLOWED_FIXED_TOKENS: frozenset[str] = frozenset(
    {FIRST_NAME_TOKEN, "{rep_name}", "{rep_title}", "{company_line}", "{rep_phone}"}
)
TOKEN_PATTERN = re.compile(r"\{[^{}]*\}")

# Stable section names; the composer, validators and review screens identify sections by name.
FOOTER_SECTION_NAME = "footer"
# D-079: every email must carry the opt-out line, so a footer must keep this word (M4-A2
# decision 9b). Compared case-insensitively.
FOOTER_REQUIRED_WORD = "unsubscribe"


@dataclass(frozen=True, slots=True)
class VoiceDefaults:
    """Default values of the one global voice (D-085)."""

    company_description: str
    differentiator: str
    tone: str
    banned_words: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SizeProfileDefaults:
    """One size band and its (empty) guidance; the employee range is fixed (D-085)."""

    key: SizeProfileKey
    name: str
    min_employees: int
    max_employees: int | None


@dataclass(frozen=True, slots=True)
class IndustryProfileDefaults:
    """One industry profile (or the General fallback) with empty guidance (D-085)."""

    key: IndustryProfileKey
    name: str


@dataclass(frozen=True, slots=True)
class SectionDefaults:
    """One section of an email structure (D-084)."""

    position: int
    name: str
    kind: SectionKind
    content: str
    max_chars: int | None = None
    is_optional: bool = False


@dataclass(frozen=True, slots=True)
class StructureDefaults:
    """One email structure with its word limits and ordered sections (D-084)."""

    step: EmailStructureStep
    name: str
    min_words: int | None
    max_words: int
    sections: tuple[SectionDefaults, ...]


# Every profile text field starts empty; only the voice below carries documented wording.
EMPTY_GUIDANCE = ""

DEFAULT_VOICE = VoiceDefaults(
    company_description="",
    # The D-038 candidate differentiators; the single lead-with message is pending leadership.
    differentiator=(
        "Salesforce expertise, customized solutions, integration capabilities and ongoing support."
    ),
    tone="clear, practical, peer-to-peer",
    # The two examples named in Q-CONTENT-09 check 6; the admin extends the list.
    banned_words=("guarantee", "100%"),
)

DEFAULT_SIZE_PROFILES: tuple[SizeProfileDefaults, ...] = (
    SizeProfileDefaults(SizeProfileKey.SMB, "SMB", 1, 200),
    SizeProfileDefaults(SizeProfileKey.MID_MARKET, "Mid-market", 201, 1000),
    SizeProfileDefaults(SizeProfileKey.ENTERPRISE, "Enterprise", 1001, None),
)

DEFAULT_INDUSTRY_PROFILES: tuple[IndustryProfileDefaults, ...] = (
    IndustryProfileDefaults(IndustryProfileKey.MANUFACTURING, "Manufacturing"),
    IndustryProfileDefaults(IndustryProfileKey.REAL_ESTATE, "Real Estate"),
    IndustryProfileDefaults(IndustryProfileKey.HOSPITALITY, "Hospitality"),
    IndustryProfileDefaults(IndustryProfileKey.HEALTHCARE, "Healthcare"),
    IndustryProfileDefaults(IndustryProfileKey.IT_SERVICES, "IT/Services"),
    IndustryProfileDefaults(IndustryProfileKey.GENERAL, "General"),
)

_GREETING_TEXT = f"Hi {FIRST_NAME_TOKEN},"
# The composer drops a signature line whose value is missing (for example no phone).
_SIGNATURE_CONTENT = "{rep_name}\n{rep_title}\n{company_line}\n{rep_phone}"
# Wording is the Q-COMP-04 opt-out line; the final text and postal address (Q-COMP-05,
# Q-COMP-06) are still open and are gated before real sending (D-081).
_FOOTER_CONTENT = "Alphaleo Technologies. Reply with 'unsubscribe' to opt out."

DEFAULT_STRUCTURES: tuple[StructureDefaults, ...] = (
    StructureDefaults(
        step=EmailStructureStep.FIRST_EMAIL,
        name="First email",
        min_words=80,
        max_words=120,
        sections=(
            SectionDefaults(
                1,
                "subject",
                SectionKind.AI,
                "Write a subject line of 60 characters or fewer that is specific to this "
                "lead's company or role.",
                max_chars=60,
            ),
            SectionDefaults(2, "greeting", SectionKind.FIXED, _GREETING_TEXT),
            SectionDefaults(
                3,
                "opening",
                SectionKind.AI,
                "Write 1 to 2 sentences specific to this lead (their role, company or situation).",
            ),
            SectionDefaults(
                4,
                "relevance",
                SectionKind.AI,
                "Write 2 to 3 sentences linking one Alphaleo offering to this lead's likely need.",
            ),
            SectionDefaults(
                5,
                "proof_point",
                SectionKind.AI,
                "Optionally add one proof point taken only from the approved knowledge items "
                "supplied; leave it out when none fits.",
                is_optional=True,
            ),
            SectionDefaults(
                6,
                "call_to_action",
                SectionKind.FIXED,
                "Would a 15-minute call next week be useful?",
            ),
            SectionDefaults(7, "signature", SectionKind.FIXED, _SIGNATURE_CONTENT),
            SectionDefaults(8, FOOTER_SECTION_NAME, SectionKind.FIXED, _FOOTER_CONTENT),
        ),
    ),
    StructureDefaults(
        step=EmailStructureStep.FOLLOW_UP_1,
        name="Follow-up 1",
        min_words=None,
        max_words=70,
        sections=(
            SectionDefaults(1, "greeting", SectionKind.FIXED, _GREETING_TEXT),
            SectionDefaults(
                2,
                "body",
                SectionKind.AI,
                "Write a short follow-up with a new angle or benefit that does not repeat "
                "the first email.",
            ),
            SectionDefaults(
                3,
                "call_to_action",
                SectionKind.FIXED,
                "If it would help, I can send over a short overview.",
            ),
            SectionDefaults(4, "signature", SectionKind.FIXED, _SIGNATURE_CONTENT),
            SectionDefaults(5, FOOTER_SECTION_NAME, SectionKind.FIXED, _FOOTER_CONTENT),
        ),
    ),
    StructureDefaults(
        step=EmailStructureStep.FOLLOW_UP_2,
        name="Follow-up 2",
        min_words=None,
        max_words=50,
        sections=(
            SectionDefaults(1, "greeting", SectionKind.FIXED, _GREETING_TEXT),
            SectionDefaults(2, "close", SectionKind.AI, "Write a short, friendly close."),
            SectionDefaults(
                3,
                "closing_line",
                SectionKind.FIXED,
                "If this isn't a priority, just let me know and I won't follow up.",
            ),
            SectionDefaults(4, "signature", SectionKind.FIXED, _SIGNATURE_CONTENT),
            SectionDefaults(5, FOOTER_SECTION_NAME, SectionKind.FIXED, _FOOTER_CONTENT),
        ),
    ),
)

SIZE_DEFAULTS_BY_KEY: dict[SizeProfileKey, SizeProfileDefaults] = {
    profile.key: profile for profile in DEFAULT_SIZE_PROFILES
}
INDUSTRY_DEFAULTS_BY_KEY: dict[IndustryProfileKey, IndustryProfileDefaults] = {
    profile.key: profile for profile in DEFAULT_INDUSTRY_PROFILES
}
STRUCTURE_DEFAULTS_BY_STEP: dict[EmailStructureStep, StructureDefaults] = {
    structure.step: structure for structure in DEFAULT_STRUCTURES
}
