"""Built-in default voice, profiles and email structures, kept in code (M4-A2).

Needed because "restore defaults" (D-112) and the seed script must both return to the same
values, so they live here once instead of being frozen inside a migration. Only wording that the
approved documents give is filled in (D-084, D-085, D-038, Q-CONTENT-07); the company description
and the guidance of industries without approved wording stay empty until an admin writes them
(M4-A2 decision 2); the three size profiles carry their approved default guidance (T-605), so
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
# {rep_title_line} is "<title> - <company>" (or just the company without a title) and the four
# {company_*} tokens come from the company details (content/company_profile.py, T-523). There is
# deliberately no logo token: the logo is used only by the HTML signature built at send time.
FIRST_NAME_TOKEN = "{first_name}"
ALLOWED_FIXED_TOKENS: frozenset[str] = frozenset(
    {
        FIRST_NAME_TOKEN,
        "{rep_name}",
        "{rep_title}",
        "{rep_title_line}",
        "{company_line}",
        "{rep_phone}",
        "{company_website}",
        "{company_linkedin}",
        "{company_location}",
        "{company_tagline}",
    }
)
TOKEN_PATTERN = re.compile(r"\{[^{}]*\}")

# Stable section names; the composer, validators and review screens identify sections by name.
FOOTER_SECTION_NAME = "footer"
# The section the word limits stop at: only the text before it counts (T-523 follow-up).
SIGNATURE_SECTION_NAME = "signature"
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
    """One size band and its default guidance; the employee range is fixed (D-085).

    The five guidance texts carry the approved wording below; "reset to default" returns to
    exactly these texts.
    """

    key: SizeProfileKey
    name: str
    min_employees: int
    max_employees: int | None
    pain_points: str = ""
    offerings: str = ""
    tone: str = ""
    avoid: str = ""
    example_phrases: str = ""


@dataclass(frozen=True, slots=True)
class IndustryProfileDefaults:
    """One industry profile (or the General fallback) with its default guidance (D-085, T-203).

    The five guidance texts default to empty; Manufacturing, Real Estate, Retail and General
    carry the approved wording below, and "reset to default" returns to exactly these texts.
    """

    key: IndustryProfileKey
    name: str
    pain_points: str = ""
    offerings: str = ""
    tone: str = ""
    avoid: str = ""
    example_phrases: str = ""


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


# Industries without approved wording start empty.
EMPTY_GUIDANCE = ""

# Fixed company wording (T-201): seeded on first start and re-applied by "Restore default voice".
DEFAULT_VOICE = VoiceDefaults(
    company_description=(
        "Alphaleo is a technology consulting and digital transformation company that helps "
        "businesses modernise operations through Salesforce, CRM, AI, data engineering, cloud "
        "solutions, and system integration. It provides end-to-end services, from business "
        "consulting and technology strategy to implementation and managed services. The company "
        "focuses on delivering scalable technology solutions that improve business efficiency, "
        "customer experience, and growth."
    ),
    differentiator=(
        "Salesforce expertise, customised business solutions, seamless integration "
        "capabilities, and ongoing technical support to ensure optimal performance and "
        "scalability."
    ),
    tone="Clear, practical, peer-to-peer.",
    # One banned phrase, matched as a whole phrase by the banned-words validator.
    banned_words=("guarantee 100%",),
)

# Example phrases are one per line, as for the industry profiles below.
DEFAULT_SIZE_PROFILES: tuple[SizeProfileDefaults, ...] = (
    SizeProfileDefaults(
        SizeProfileKey.SMB,
        "SMB",
        1,
        200,
        pain_points=(
            "Limited IT budgets and technical resources, manual business processes, "
            "disconnected software systems, difficulty managing customer data, lack of in-house "
            "technical expertise, and challenges scaling operations efficiently."
        ),
        offerings=(
            "Affordable Salesforce implementation and customisation, CRM automation, business "
            "process optimisation, AI-powered workflows, cloud solutions, data integration, and "
            "ongoing technical support."
        ),
        tone=(
            "Friendly, practical, conversational, and approachable. Keep communication simple "
            "and concise. Focus on affordability, quick implementation, reduced manual work, "
            "and immediate business value."
        ),
        avoid=(
            "Complex technical jargon, enterprise-level architecture discussions, expensive "
            "transformation proposals, lengthy explanations, unrealistic ROI promises, and "
            "assuming they have dedicated IT teams."
        ),
        example_phrases=(
            "We help growing businesses simplify their operations through smarter CRM "
            "workflows.\n"
            "Would improving your customer management processes be a priority for your team?\n"
            "We can help reduce repetitive tasks and make your existing systems work more "
            "efficiently."
        ),
    ),
    SizeProfileDefaults(
        SizeProfileKey.MID_MARKET,
        "Mid-market",
        201,
        1000,
        pain_points=(
            "Growing operational complexity, disconnected business systems, inefficient "
            "cross-department workflows, inconsistent customer data, challenges integrating "
            "existing platforms, limited process visibility, increasing operational costs, and "
            "difficulty scaling technology infrastructure."
        ),
        offerings=(
            "Salesforce implementation and optimisation, CRM customisation, enterprise system "
            "integration, AI-powered business automation, data engineering and analytics, cloud "
            "modernisation, workflow automation, and scalable technology solutions."
        ),
        tone=(
            "Professional, consultative, confident, and collaborative. Balance business "
            "outcomes with technical value. Focus on operational efficiency, scalability, "
            "integration capabilities, and measurable improvements."
        ),
        avoid=(
            "Overly casual language, generic sales pitches, unsupported ROI claims, excessive "
            "technical jargon, one-size-fits-all solutions, and focusing only on short-term "
            "cost savings."
        ),
        example_phrases=(
            "We help growing organisations streamline operations by connecting their CRM and "
            "business systems.\n"
            "Are disconnected systems creating challenges for your teams as the business "
            "scales?\n"
            "Our team can help improve process visibility and automate workflows across "
            "departments."
        ),
    ),
    SizeProfileDefaults(
        SizeProfileKey.ENTERPRISE,
        "Enterprise",
        1001,
        None,
        pain_points=(
            "Complex legacy infrastructure, large-scale system integration challenges, "
            "fragmented enterprise data, governance and security requirements, inefficient "
            "cross-functional processes, difficulties modernising existing platforms, "
            "scalability constraints, and the need for reliable enterprise-wide technology "
            "solutions."
        ),
        offerings=(
            "Enterprise Salesforce transformation, complex CRM and system integration, "
            "AI-driven enterprise automation, data engineering and analytics platforms, cloud "
            "modernisation, enterprise architecture consulting, large-scale workflow "
            "optimisation, and ongoing managed technology services."
        ),
        tone=(
            "Formal, strategic, executive-level, and consultative. Communicate with confidence "
            "and precision. Emphasise business transformation, enterprise scalability, "
            "integration reliability, governance, long-term value, and strategic technology "
            "alignment."
        ),
        avoid=(
            "Overly casual communication, aggressive sales language, unsupported performance "
            "guarantees, simplistic technical assumptions, unverified security claims, generic "
            "proposals, and promises of immediate enterprise-wide transformation."
        ),
        example_phrases=(
            "We work with organisations to modernise enterprise technology environments and "
            "improve integration across business systems.\n"
            "Are enterprise data integration and platform scalability among your current "
            "technology priorities?\n"
            "We would welcome an opportunity to understand your existing technology landscape "
            "and explore potential areas for improvement."
        ),
    ),
)

_SEMI_FORMAL_TONE = (
    "Professional, polite, and consultative. Semi-formal, concise, with a soft call to action."
)
_FRIENDLY_TONE = (
    "Professional, friendly, and consultative. Semi-formal, concise, with a soft call to action."
)
_AVOID_WITH_FEATURE_LISTS = (
    "Pushy language, Salesforce jargon, guaranteed results or ROI claims, long feature lists, "
    "mentioning competitors."
)

# Example phrases are one per line, as the AI assist guide for the box asks.
DEFAULT_INDUSTRY_PROFILES: tuple[IndustryProfileDefaults, ...] = (
    IndustryProfileDefaults(
        IndustryProfileKey.MANUFACTURING,
        "Manufacturing",
        pain_points=(
            "Leads, RFQs, and enquiries scattered across teams; no pipeline visibility or "
            "reliable forecasting; manual follow-ups and approvals; disconnected ERP systems."
        ),
        offerings=(
            "Salesforce CRM for leads, RFQs, and opportunities; pipeline visibility and "
            "forecasting; workflow automation; real-time dashboards; ERP integration."
        ),
        tone=_SEMI_FORMAL_TONE,
        avoid=(
            "Pushy language, Salesforce jargon, guaranteed results or ROI claims, implying ERP "
            "replacement, mentioning competitors."
        ),
        example_phrases=(
            "Are you getting full visibility into your manufacturing sales pipeline?\n"
            "Salesforce can help bring these processes into one platform.\n"
            "Would you be open to a brief 15-minute discovery discussion next week?"
        ),
    ),
    IndustryProfileDefaults(
        IndustryProfileKey.REAL_ESTATE,
        "Real Estate",
        pain_points=(
            "Property inquiries and leads scattered across channels; poor tracking of buyer "
            "journeys, brokers, and inventory; slow follow-ups; limited visibility into "
            "bookings and team performance."
        ),
        offerings=(
            "Salesforce CRM for inquiries, leads, and buyer journeys; centralized customer, "
            "broker, and project management; pipeline and bookings visibility; automated "
            "reminders and lead assignment; reporting and insights."
        ),
        tone=_FRIENDLY_TONE,
        avoid=_AVOID_WITH_FEATURE_LISTS,
        example_phrases=(
            "Exploring Salesforce CRM for your real estate business.\n"
            "Streamline sales and customer management using Salesforce CRM.\n"
            "Respond faster and close deals more efficiently.\n"
            "Happy to schedule a quick 15-minute discussion to understand your current process."
        ),
    ),
    IndustryProfileDefaults(
        IndustryProfileKey.RETAIL,
        "Retail",
        pain_points=(
            "Fragmented customer data; manual order tracking; limited inventory visibility; "
            "delayed follow-ups; poor coordination across sales, operations, and supply chain."
        ),
        offerings=(
            "Salesforce for end-to-end visibility (lead, order, inventory, delivery); "
            "centralized customer, vendor, and partner data; inventory and order management; "
            "automated follow-ups and approvals; real-time sales and store dashboards; "
            "scalability across locations and channels."
        ),
        tone=_FRIENDLY_TONE,
        avoid=_AVOID_WITH_FEATURE_LISTS,
        example_phrases=(
            "Still exploring ways to improve sales visibility?\n"
            "Streamline sales operations, improve inventory visibility, and enhance customer "
            "experience.\n"
            "Bring everything into one centralized platform.\n"
            "I'd love to understand how you're currently managing your sales and operations.\n"
            "Would you be open to a quick 15-20 minute conversation next week?"
        ),
    ),
    IndustryProfileDefaults(IndustryProfileKey.HOSPITALITY, "Hospitality"),
    IndustryProfileDefaults(IndustryProfileKey.HEALTHCARE, "Healthcare"),
    IndustryProfileDefaults(IndustryProfileKey.IT_SERVICES, "IT/Services"),
    IndustryProfileDefaults(
        IndustryProfileKey.GENERAL,
        "General",
        pain_points=(
            "Scattered data; manual tracking; limited visibility into sales activities; missed "
            "follow-ups."
        ),
        offerings=(
            "Salesforce for end-to-end sales cycle visibility; unified customer, partner, and "
            "internal data; automated follow-ups and processes; real-time pipeline and "
            "performance tracking; scalable setup for growth."
        ),
        tone=_SEMI_FORMAL_TONE,
        avoid=_AVOID_WITH_FEATURE_LISTS,
        example_phrases=(
            "Improving sales visibility and 360° customer experience with Salesforce.\n"
            "Improve sales visibility, process efficiency, and team coordination.\n"
            "I'd be glad to understand how you're currently managing your sales and operations.\n"
            "Would you be open to a quick 15-20 minute conversation?"
        ),
    ),
)

_GREETING_TEXT = f"Hi {FIRST_NAME_TOKEN},"
# The composer drops a signature line whose value is missing (for example no tagline), so the
# quote marks around the tagline never stay behind alone. Existing rows keep their old text until
# an admin edits them or uses "Restore default" (T-523).
_SIGNATURE_CONTENT = (
    "{rep_name}\n"
    "{rep_title_line}\n"
    "Website: {company_website}\n"
    "LinkedIn: {company_linkedin}\n"
    "{company_location}\n"
    '"{company_tagline}"'
)
# Wording is the Q-COMP-04 opt-out line; the final text and postal address (Q-COMP-05,
# Q-COMP-06) are still open and are gated before real sending (D-081).
_FOOTER_CONTENT = "Alphaleo Technologies. To opt out, click Unsubscribe."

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
                "Write 1 to 2 sentences specific to this lead (their role, company, or situation). "
                "Do not include a greeting or salutation (e.g., 'Hi ...') because the greeting "
                "is already inserted as a fixed section.",
            ),
            SectionDefaults(
                4,
                "relevance",
                SectionKind.AI,
                "Write 2 to 3 sentences linking one Alphaleo offering to this lead's likely need. "
                "You may use a supplied knowledge item with role offering when it fits; otherwise "
                "write it without one.",
            ),
            SectionDefaults(
                5,
                "proof_point",
                SectionKind.AI,
                "Optionally add one proof point taken only from a supplied knowledge item with "
                "role proof, and only when it directly fits this lead's industry or need. Leave "
                "this section out entirely when none fits.",
                is_optional=True,
            ),
            SectionDefaults(
                6,
                "call_to_action",
                SectionKind.FIXED,
                "Would a 15-minute call be useful?",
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
                "Write a concise follow-up message relevant to this lead's role and company. Do "
                "not start with a greeting or salutation (e.g., 'Hi ...') and do not add a call "
                "to action or signature—those sections are fixed and inserted automatically.",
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
            SectionDefaults(
                2,
                "close",
                SectionKind.AI,
                "Write a concise follow-up message relevant to this lead's role and company. Do "
                "not start with a greeting or salutation (e.g., 'Hi ...') and do not add a call "
                "to action or signature—those sections are fixed and inserted automatically.",
            ),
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
