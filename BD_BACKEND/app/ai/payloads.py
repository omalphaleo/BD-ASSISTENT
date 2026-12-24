"""The privacy-safe message sent to the AI for one lead's three emails (M4-A4, plan section 9).

Needed because the AI may see only what the allow-list names: the lead's first name, role and
company-level facts, the merged writing guidance, up to three approved knowledge items (each
with its role), the four offerings and each email's AI sections with their limits. It must
never see an email address, a phone number or a LinkedIn URL (ai-adapter rule, D-062). LeadFacts
has no such field, but free text can still hold one (a messy job title, a knowledge-item
body, a rep's feedback), so every text goes through redact_contact_details() and the
finished payload is scanned once more; a
leftover raises PayloadPrivacyError and nothing is sent (fail closed, approved M4-A4 decision 4).
Fixed sections are never in the payload except as a word count, so the AI cannot rewrite them.
drafting.py calls build_draft_payload() and sends the text it returns.
"""

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from app.ai.composer import STEP_KEYS, fixed_word_count
from app.ai.contracts import LeadFacts, RepSignature
from app.ai.lead_cleaning import ROLE_ANGLES, clean_lead, role_family
from app.ai.retrieval import knowledge_role
from app.ai.validators import ALPHALEO_OFFERINGS, StructureSpec
from app.content.guidance import ResolvedGuidance
from app.content.models import KnowledgeItem, SectionKind

# What replaces a removed contact detail. The AI might echo it, and validator 3 then fails the
# draft because of the square brackets, so it can never reach a prospect.
REDACTION_MARKER = "[removed]"
# Rep feedback is advice, not a document: a bound keeps it from flooding the prompt (approved).
FEEDBACK_MAX_CHARS = 500
# A run of digits and separators is a phone number from this many digits on; shorter runs are
# years, counts and the like. Years such as "2020-2024" reach 8 digits and are removed too:
# removing a harmless number costs the AI nothing, missing a phone number would be a leak.
MIN_PHONE_DIGITS = 7
# Replaces the seeded "2 to 3 sentences" so the local model gets one rule, not two (T-697).
LOCAL_RELEVANCE_INSTRUCTION = (
    "Write exactly 3 sentences, 55 to 70 words together, linking one Alphaleo offering to the "
    "angle in guidance."
)

_EMAIL = re.compile(r"[^\s@<>()\[\]\",;]+@[^\s@<>()\[\]\",;]+")
_LINKEDIN = re.compile(r"(?:https?://)?(?:[\w-]+\.)*linkedin\.com\S*", re.IGNORECASE)
_PHONE_RUN = re.compile(r"(?<![\w@])\+?\(?\d[\d\s().-]{5,}\d(?!\w)")
# Keys whose value is an identifier, not text: a UUID is long digit runs but not a phone number.
_ID_KEYS = frozenset({"id"})


class PayloadPrivacyError(Exception):
    """The finished payload still holds an email address, phone number or LinkedIn URL.

    A failure of the app, not of the lead or the AI: it means redaction missed a field, so the
    call is stopped before anything leaves the server.
    """


@dataclass(frozen=True, slots=True)
class BuiltPayload:
    """The text to send and how many contact details were removed on the way (never which)."""

    text: str
    redaction_count: int


def _digits(text: str) -> int:
    """How many digits a text holds."""
    return sum(character.isdigit() for character in text)


def _phone_replacement(counter: list[int]) -> Callable[[re.Match[str]], str]:
    """Return a re.sub callback that removes a digit run only when it is long enough."""

    def replace(match: re.Match[str]) -> str:
        if _digits(match.group(0)) < MIN_PHONE_DIGITS:
            return match.group(0)
        counter[0] += 1
        return REDACTION_MARKER

    return replace


def redact_contact_details(text: str) -> tuple[str, int]:
    """Replace every email address, LinkedIn URL and phone number in `text` with a marker.

    Returns:
        The cleaned text and how many details were removed (the count is safe to log).
    """
    removed = [0]

    def count_and_mark(_: re.Match[str]) -> str:
        removed[0] += 1
        return REDACTION_MARKER

    # Emails first: an address contains digits that the phone pattern could otherwise claim.
    cleaned = _EMAIL.sub(count_and_mark, text)
    cleaned = _LINKEDIN.sub(count_and_mark, cleaned)
    cleaned = _PHONE_RUN.sub(_phone_replacement(removed), cleaned)
    return cleaned, removed[0]


def contains_contact_details(text: str) -> bool:
    """True when `text` still holds an email address, LinkedIn URL or phone number."""
    # Searches the patterns directly instead of calling redact_contact_details(), so the final
    # guard still works if redaction is ever skipped or broken.
    return bool(
        _EMAIL.search(text)
        or _LINKEDIN.search(text)
        or any(_digits(m.group(0)) >= MIN_PHONE_DIGITS for m in _PHONE_RUN.finditer(text))
    )


def _clean_tree(value: Any, removed: list[int]) -> Any:
    """Redact every string in a nested dict/list, leaving identifier values untouched."""
    if isinstance(value, str):
        cleaned, count = redact_contact_details(value)
        removed[0] += count
        return cleaned
    if isinstance(value, dict):
        return {
            key: item if key in _ID_KEYS else _clean_tree(item, removed)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_clean_tree(item, removed) for item in value]
    return value


def _assert_clean(value: Any) -> None:
    """Scan the finished payload once more; raise if any string still holds a contact detail.

    Raises:
        PayloadPrivacyError: a string still matches. The text is never put in the message.
    """
    if isinstance(value, str):
        if contains_contact_details(value):
            raise PayloadPrivacyError("The AI payload still holds a contact detail")
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in _ID_KEYS:
                _assert_clean(item)
    elif isinstance(value, list | tuple):
        for item in value:
            _assert_clean(item)


def _step_block(structure: StructureSpec, lead: LeadFacts, rep: RepSignature) -> dict[str, Any]:
    """One email's AI sections and word budget.

    The fixed sections are summarized only as a word count: the validators count the rendered
    body before its signature (M4-A3, T-523), so the AI is asked for the total limit minus the
    fixed words before the signature (approved M4-A4 decision 7). The rep's signature is never
    counted and never sent.
    """
    fixed_words = fixed_word_count(structure, lead, rep)
    return {
        "word_limits": {
            "total_min": structure.min_words,
            "total_max": structure.max_words,
            "ai_min": (
                max(structure.min_words - fixed_words, 0)
                if structure.min_words is not None
                else None
            ),
            "ai_max": max(structure.max_words - fixed_words, 0),
        },
        "sections": [
            {
                "name": section.name,
                "instruction": section.content,
                "max_chars": section.max_chars,
                "optional": section.is_optional,
            }
            for section in structure.sections
            if section.kind == SectionKind.AI
        ],
    }


def _narrow_for_local_model(payload: dict[str, Any], lead: LeadFacts) -> None:
    """Replace the profile selling points with the single angle of the lead's role."""
    family = role_family(lead.job_title, lead.department)
    payload["lead"]["role_family"] = family.value
    payload["guidance"] = {"angle": ROLE_ANGLES[family], "avoid": payload["guidance"]["avoid"]}
    for section in payload["steps"][STEP_KEYS[0]]["sections"]:
        if section["name"] == "relevance":
            section["instruction"] = LOCAL_RELEVANCE_INSTRUCTION


def build_draft_payload(
    *,
    lead: LeadFacts,
    rep: RepSignature,
    guidance: ResolvedGuidance,
    knowledge_items: Sequence[KnowledgeItem],
    structures: Sequence[StructureSpec],
    feedback: str | None,
    local_model: bool = False,
) -> BuiltPayload:
    """Build the allow-listed user message for one lead's sequence.

    Args:
        lead: The lead's facts (no contact fields exist on it).
        rep: The sending rep; only used to count the fixed signature's words, never sent.
        guidance: The merged voice, size and industry guidance.
        knowledge_items: The approved items retrieval supplied (at most three, possibly none).
            Each carries its role; the similarity score is never sent.
        structures: The three email structures in step order.
        feedback: Optional rep or retry guidance for a regeneration; capped and redacted.
        local_model: send a local model only the role's one angle instead of the profile pain
            points, offerings and example phrases, which it repeats as facts (T-697).

    Returns:
        The JSON text and the number of contact details removed.

    Raises:
        PayloadPrivacyError: a contact detail survived redaction (fail closed).
    """
    steps = {
        key: _step_block(structure, lead, rep)
        for key, structure in zip(STEP_KEYS, structures, strict=True)
    }
    # The word budget above counts the real greeting; the model sees only cleaned values.
    lead = clean_lead(lead)
    payload: dict[str, Any] = {
        "lead": {
            "first_name": lead.first_name or None,
            "job_title": lead.job_title,
            "seniority": lead.seniority,
            "department": lead.department,
            "location": lead.location,
        },
        "company": {
            "name": lead.company_name,
            "industry": lead.industry,
            "employee_count": lead.employee_count,
            "technologies": list(lead.technologies),
            "funding_stage": lead.funding_stage,
        },
        "voice": {
            "description": guidance.company_description,
            "differentiator": guidance.differentiator,
            "tone": guidance.tone,
            "banned_phrases": list(guidance.banned_words),
        },
        "guidance": {
            "pain_points": guidance.pain_points,
            "offerings_to_lead_with": guidance.offerings,
            "example_phrases": guidance.example_phrases,
            "avoid": guidance.avoid,
            "size_profile": guidance.size_profile,
            "industry_profile": guidance.industry_profile,
        },
        "offerings": list(ALPHALEO_OFFERINGS),
        "knowledge_items": [
            {
                "id": str(item.id),
                "type": item.type.value,
                # proof (case study) or offering (solution): what the model may use it for.
                "role": knowledge_role(item).value,
                "title": item.title,
                "body": item.body,
            }
            for item in knowledge_items
        ],
        "steps": steps,
        "feedback": feedback.strip() if feedback and feedback.strip() else None,
    }
    if local_model:
        _narrow_for_local_model(payload, lead)
    removed = [0]
    cleaned = _clean_tree(payload, removed)
    # Cap after redaction: cutting first could leave half a phone number that no longer matches.
    if cleaned["feedback"] is not None:
        cleaned["feedback"] = cleaned["feedback"][:FEEDBACK_MAX_CHARS]
    _assert_clean(cleaned)
    return BuiltPayload(text=json.dumps(cleaned, ensure_ascii=False), redaction_count=removed[0])
