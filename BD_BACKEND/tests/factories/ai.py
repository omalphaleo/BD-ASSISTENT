"""Test factories for the validators: synthetic leads, reps, rendered emails and requests.

Needed so validator tests build a realistic, valid three-step email in one line and change only
the part a test is about (M4-A3). The renderer below stands in for the real composer (M4-A4): it
fills the default structures of app.content.defaults the same way (tokens substituted, lines whose
value is missing dropped), so a "clean" email here passes every check. All data is synthetic.
"""

import uuid
from collections.abc import Mapping

from app.ai.contracts import DraftedEmail, LeadFacts, RepSignature, ValidationRequest
from app.ai.validators import SectionSpec, StructureSpec
from app.content.company_rules import signature_title_line
from app.content.defaults import DEFAULT_STRUCTURES, STRUCTURE_DEFAULTS_BY_STEP
from app.content.models import EmailStructureStep, SectionKind

DEFAULT_LEAD = LeadFacts(
    first_name="Priya",
    job_title="VP Operations",
    seniority="VP",
    department="Operations",
    location="Pune, India",
    company_name="Acme Test Co",
    industry="Manufacturing",
    employee_count=250,
    technologies=("Salesforce",),
    funding_stage=None,
)
DEFAULT_REP = RepSignature(
    name="Sam Rivera",
    title="Account Executive",
    company_line="Alphaleo Technologies",
    phone="+1 555 0100",
)

# A clean AI text for each step; together with the fixed sections it passes all nine checks.
CLEAN_SUBJECT = "Streamlining operations at Acme Test Co"
CLEAN_AI_SECTIONS: dict[int, dict[str, str]] = {
    1: {
        "opening": (
            "I noticed that Acme Test Co runs a growing manufacturing operation, and as VP "
            "Operations you probably juggle many moving parts across teams and systems every week."
        ),
        "relevance": (
            "At Alphaleo we help teams like yours get more from Salesforce through optimization "
            "of existing setups, so reporting stays clear and processes stay consistent as the "
            "business grows. Many operations leaders find that a tidy CRM saves hours each week "
            "and keeps handoffs between departments smooth."
        ),
    },
    2: {
        "body": (
            "One more thought: a short review of your current Salesforce setup often reveals "
            "quick wins that free up time for your team."
        )
    },
    3: {"close": "Happy to leave it here if the timing is wrong."},
}

_STEPS = list(EmailStructureStep)


def structure_spec(step: int) -> StructureSpec:
    """The default structure of an email step (1 to 3) as the checks see it."""
    default = STRUCTURE_DEFAULTS_BY_STEP[_STEPS[step - 1]]
    return StructureSpec(
        min_words=default.min_words,
        max_words=default.max_words,
        sections=tuple(
            SectionSpec(s.name, s.kind, s.content, s.max_chars, s.is_optional)
            for s in default.sections
        ),
    )


def _fill_tokens(content: str, values: Mapping[str, str | None]) -> str:
    """Substitute tokens line by line, dropping a line whose token has no value."""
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


def render_body(
    step: int,
    ai_sections: Mapping[str, str],
    lead: LeadFacts = DEFAULT_LEAD,
    rep: RepSignature = DEFAULT_REP,
) -> str:
    """Render the final text of an email the way the composer will: sections in order."""
    values = {
        "{first_name}": lead.first_name,
        "{rep_name}": rep.name,
        "{rep_title}": rep.title,
        # Same join as the composer (T-523): "<title> - <company>" or just the company.
        "{rep_title_line}": signature_title_line(rep.title, rep.company_line),
        "{company_line}": rep.company_line,
        "{rep_phone}": rep.phone,
        "{company_website}": rep.company_website,
        "{company_linkedin}": rep.company_linkedin,
        "{company_location}": rep.company_location,
        "{company_tagline}": rep.company_tagline,
    }
    default = STRUCTURE_DEFAULTS_BY_STEP[_STEPS[step - 1]]
    blocks: list[str] = []
    for section in default.sections:
        if section.kind == SectionKind.FIXED:
            blocks.append(_fill_tokens(section.content, values))
        elif section.name != "subject" and ai_sections.get(section.name, "").strip():
            blocks.append(ai_sections[section.name])
    return "\n\n".join(block for block in blocks if block)


def make_email(
    step: int = 1,
    *,
    subject: str = CLEAN_SUBJECT,
    ai_sections: Mapping[str, str] | None = None,
    lead: LeadFacts = DEFAULT_LEAD,
    rep: RepSignature = DEFAULT_REP,
    body: str | None = None,
) -> DraftedEmail:
    """Build an email; by default a clean one, with `body` overriding the rendered text."""
    sections = dict(CLEAN_AI_SECTIONS[step] if ai_sections is None else ai_sections)
    return DraftedEmail(
        step=step,
        subject=subject,
        ai_sections=sections,
        body=render_body(step, sections, lead, rep) if body is None else body,
    )


def make_validation_request(
    person_id: uuid.UUID,
    *,
    email: DraftedEmail | None = None,
    lead: LeadFacts = DEFAULT_LEAD,
    knowledge_item_ids: tuple[uuid.UUID, ...] = (),
) -> ValidationRequest:
    """Build a ValidationRequest for a person; the email defaults to a clean first email."""
    return ValidationRequest(
        draft=email or make_email(),
        lead=lead,
        allowed_knowledge_item_ids=knowledge_item_ids,
        person_id=person_id,
    )


ALL_DEFAULT_STEPS = tuple(range(1, len(DEFAULT_STRUCTURES) + 1))
