"""Build the final text of an email from its structure and the AI-written sections (M4-A4).

Needed so the fixed parts (greeting, call to action, signature, footer) are always inserted by
the app and never written by the AI or edited by a rep (D-084, D-112): the AI and the rep supply
only AI sections, and this module is the single place that turns them into the email W2 stores.
compose_email() backs the engine's draft_sequence and render_email; any section name that is not
an AI section of the step is refused, which is the server-side guard against a crafted request.
Fixed text takes the five placeholders of app.content.defaults; a line whose value is missing
(a rep without a phone) is dropped, matching what validator 1 expects.
"""

from collections.abc import Mapping

from app.ai.contracts import DraftedEmail, LeadFacts, RepSignature
from app.ai.validators import SUBJECT_SECTION_NAME, StructureSpec
from app.content.defaults import FIRST_NAME_TOKEN
from app.content.models import EmailStructureStep, SectionKind

# The key of each email in the AI's answer and in the engine's output, in step order.
STEP_KEYS: tuple[str, ...] = tuple(step.value for step in EmailStructureStep)
# Blocks (sections) are separated by a blank line, as in the validators' own test renderer.
BLOCK_SEPARATOR = "\n\n"


def _token_values(lead: LeadFacts, rep: RepSignature) -> dict[str, str | None]:
    """The text each fixed-section placeholder stands for."""
    return {
        FIRST_NAME_TOKEN: lead.first_name,
        "{rep_name}": rep.name,
        "{rep_title}": rep.title,
        "{company_line}": rep.company_line,
        "{rep_phone}": rep.phone,
    }


def _fill_tokens(content: str, values: Mapping[str, str | None]) -> str:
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


def compose_email(
    structure: StructureSpec,
    step: int,
    ai_sections: Mapping[str, str],
    lead: LeadFacts,
    rep: RepSignature,
) -> DraftedEmail:
    """Render one email: fixed sections filled by the app, AI sections inserted as given.

    The subject is an AI section of the first email only; it is kept in `ai_sections` (so a rep
    can edit it) and mirrored in `subject`, collapsed to one line so it cannot carry a line
    break into the mail header. Follow-ups have no subject: they are replies in the first
    email's thread (approved M4-A4 decision 6). Missing or empty AI sections are not an error
    here; validator 1 fails the email instead.

    Args:
        structure: The step's structure (word limits and ordered sections).
        step: 1 for the first email, 2 and 3 for the follow-ups.
        ai_sections: AI-written text by section name; may include "subject" for step 1.
        lead: The lead's facts (the first name fills the greeting).
        rep: The rep whose details fill the signature.

    Raises:
        ValueError: a section name is not an AI section of this step (a fixed section or an
            unknown name). Plain ValueError on purpose: campaigns code may catch it without
            importing anything from app.ai beyond the contract.
    """
    ai_names = {s.name for s in structure.sections if s.kind == SectionKind.AI}
    not_allowed = sorted(set(ai_sections) - ai_names)
    if not_allowed:
        raise ValueError(f"Sections not editable for this email: {', '.join(not_allowed)}")

    cleaned = {name: text.strip() for name, text in ai_sections.items()}
    values = _token_values(lead, rep)
    blocks: list[str] = []
    for section in structure.sections:
        if section.kind == SectionKind.FIXED:
            blocks.append(_fill_tokens(section.content, values))
        elif section.name != SUBJECT_SECTION_NAME and cleaned.get(section.name):
            blocks.append(cleaned[section.name])
    subject = " ".join(cleaned.get(SUBJECT_SECTION_NAME, "").split())
    if SUBJECT_SECTION_NAME in cleaned:
        cleaned[SUBJECT_SECTION_NAME] = subject
    return DraftedEmail(
        step=step,
        subject=subject,
        ai_sections=cleaned,
        body=BLOCK_SEPARATOR.join(block for block in blocks if block),
    )


def fixed_word_count(structure: StructureSpec, lead: LeadFacts, rep: RepSignature) -> int:
    """How many words the fixed sections add to the body (the email with no AI text)."""
    return len(compose_email(structure, 0, {}, lead, rep).body.split())
