"""Tests for the AI payload builder in app/ai/payloads.py (M4-A4, ai-adapter rule, D-062).

Needed because the AI must never receive an email address, phone number or LinkedIn URL, even
when one is hiding in free text (a messy job title, a knowledge-item body, a rep's feedback), and
because fixed email text and the rep's signature must never be sent for rewriting. The tests seed
every free-text field with fake contact details and check the built message is clean, that the
final guard fails closed when redaction is skipped, and that the payload carries only the
allow-listed keys. The default structures stand in for the database; no database is needed.
Synthetic data only.
"""

import dataclasses
import json
import uuid
from typing import Any

import pytest
from factories.ai import DEFAULT_LEAD, DEFAULT_REP, structure_spec

from app.ai import payloads
from app.ai.composer import fixed_word_count
from app.ai.contracts import LeadFacts
from app.ai.payloads import (
    FEEDBACK_MAX_CHARS,
    PayloadPrivacyError,
    build_draft_payload,
    redact_contact_details,
)
from app.content.guidance import ResolvedGuidance
from app.content.models import KnowledgeItem, KnowledgeItemType

# Fake details, one of each kind the rule forbids; the checks look for these exact fragments.
EMAIL = "jane.doe@example.com"
PHONE = "+1 (415) 555-0199"
LINKEDIN = "https://www.linkedin.com/in/jane-doe"
DIRTY = f"reach me at {EMAIL} or {PHONE} or {LINKEDIN}"
FORBIDDEN_FRAGMENTS = (EMAIL, "555-0199", "415", "linkedin.com", "jane-doe")

ALLOWED_TOP_LEVEL_KEYS = {
    "lead",
    "company",
    "voice",
    "guidance",
    "offerings",
    "knowledge_items",
    "steps",
    "feedback",
}


def _guidance(**overrides: Any) -> ResolvedGuidance:
    """Merged guidance with plain default texts; tests override one field."""
    values: dict[str, Any] = {
        "tone": "clear, practical",
        "company_description": "Salesforce partner",
        "differentiator": "expertise",
        "pain_points": "slow reporting",
        "offerings": "optimization",
        "example_phrases": "worth a look",
        "avoid": "hype",
        "banned_words": ("guarantee",),
        "voice_tone": "clear, practical",
        "size_profile": "Mid-market",
        "industry_profile": "Manufacturing",
    }
    values.update(overrides)
    return ResolvedGuidance(**values)


def _item(**overrides: Any) -> KnowledgeItem:
    """A transient knowledge item (never saved), as retrieval would return it."""
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "type": KnowledgeItemType.SOLUTION,
        "title": "Salesforce optimization",
        "body": "We review and tune existing Salesforce orgs.",
    }
    values.update(overrides)
    return KnowledgeItem(**values)


def _build(
    *,
    lead: LeadFacts = DEFAULT_LEAD,
    guidance: ResolvedGuidance | None = None,
    items: list[KnowledgeItem] | None = None,
    feedback: str | None = None,
) -> payloads.BuiltPayload:
    """Build a payload for the default rep and the three default structures."""
    return build_draft_payload(
        lead=lead,
        rep=DEFAULT_REP,
        guidance=guidance or _guidance(),
        knowledge_items=items if items is not None else [_item()],
        structures=[structure_spec(1), structure_spec(2), structure_spec(3)],
        feedback=feedback,
    )


def _assert_no_contact_details(text: str) -> None:
    """Fail if any fragment of the fake contact details is in the text."""
    for fragment in FORBIDDEN_FRAGMENTS:
        assert fragment not in text, fragment


@pytest.mark.parametrize(
    "lead_field", ["first_name", "job_title", "seniority", "department", "location", "company_name"]
)
def test_contact_details_in_a_lead_text_field_never_reach_the_payload(lead_field: str) -> None:
    """Each free-text lead field is cleaned: the fake email, phone and LinkedIn URL are gone."""
    lead = dataclasses.replace(DEFAULT_LEAD, **{lead_field: DIRTY})

    built = _build(lead=lead)

    _assert_no_contact_details(built.text)
    assert payloads.REDACTION_MARKER in built.text
    assert built.redaction_count == 3


def test_contact_details_in_technologies_and_funding_stage_are_removed() -> None:
    """Company-level text lists are cleaned too, not only the person's fields."""
    lead = dataclasses.replace(
        DEFAULT_LEAD, technologies=(DIRTY, "Salesforce"), funding_stage=DIRTY
    )

    built = _build(lead=lead)

    _assert_no_contact_details(built.text)


@pytest.mark.parametrize(
    "guidance_field",
    [
        "tone",
        "company_description",
        "differentiator",
        "pain_points",
        "offerings",
        "example_phrases",
        "avoid",
    ],
)
def test_contact_details_in_admin_guidance_text_are_removed(guidance_field: str) -> None:
    """Admin-written voice and profile text is cleaned in what the AI sees."""
    built = _build(guidance=_guidance(**{guidance_field: DIRTY}))

    _assert_no_contact_details(built.text)


def test_contact_details_in_banned_phrases_are_removed() -> None:
    """The banned-phrase list is free text from an admin and is cleaned as well."""
    built = _build(guidance=_guidance(banned_words=(DIRTY,)))

    _assert_no_contact_details(built.text)


def test_contact_details_in_a_knowledge_item_title_and_body_are_removed() -> None:
    """An approved item that names a company phone or address does not leak it to the AI."""
    built = _build(items=[_item(title=f"Contact {DIRTY}", body=f"Call {DIRTY} today.")])

    _assert_no_contact_details(built.text)


def test_contact_details_in_rep_feedback_are_removed() -> None:
    """A rep who types an address into regenerate feedback does not send it to the AI."""
    built = _build(feedback=f"Mention that you can {DIRTY}")

    _assert_no_contact_details(built.text)


@pytest.mark.parametrize(
    "phone",
    ["+44 20 7946 0958", "415.555.0199", "(415) 555-0199", "4155550199", "+91-98765-43210"],
)
def test_common_phone_formats_are_redacted(phone: str) -> None:
    """International, dotted, bracketed and plain phone numbers are all replaced."""
    cleaned, count = redact_contact_details(f"Call {phone} now")

    assert count == 1
    assert cleaned == f"Call {payloads.REDACTION_MARKER} now"


def test_ordinary_numbers_are_kept() -> None:
    """Counts, a year and short numbers are not phone numbers and stay in the text."""
    text = "About 250 employees in 3 offices, founded 1999, 24x7 support, 1-800 line"

    assert redact_contact_details(text) == (text, 0)


def test_knowledge_item_ids_are_not_mistaken_for_phone_numbers() -> None:
    """A UUID is long digit runs but an identifier: it must reach the AI so it can be cited."""
    item = _item(id=uuid.UUID("123e4567-e89b-12d3-a456-426614174000"))

    built = _build(items=[item])

    assert json.loads(built.text)["knowledge_items"][0]["id"] == str(item.id)


def test_each_knowledge_item_carries_its_role_and_no_score() -> None:
    """A case study is sent as role proof, a solution as offering; no similarity is in the text."""
    proof = _item(type=KnowledgeItemType.CASE_STUDY, title="A result")
    offering = _item()

    built = _build(items=[proof, offering])

    sent = json.loads(built.text)["knowledge_items"]
    assert [(entry["role"], entry["type"]) for entry in sent] == [
        ("proof", "case_study"),
        ("offering", "solution"),
    ]
    assert "similarity" not in built.text


def test_an_empty_knowledge_list_is_sent_as_an_empty_list() -> None:
    """When nothing fits the lead the payload says so with an empty list (T-618)."""
    assert json.loads(_build(items=[]).text)["knowledge_items"] == []


def test_the_final_guard_fails_closed_when_redaction_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If cleaning is bypassed, the second scan raises and no payload text is produced."""
    monkeypatch.setattr(payloads, "_clean_tree", lambda value, removed: value)

    with pytest.raises(PayloadPrivacyError) as raised:
        _build(feedback=DIRTY)

    # The error must never repeat the detail it found.
    assert EMAIL not in str(raised.value)


def test_payload_holds_only_the_allow_listed_keys_and_no_fixed_text() -> None:
    """Top-level keys are the allow-list; fixed wording and the rep's signature are absent."""
    built = _build()
    data = json.loads(built.text)

    assert set(data) == ALLOWED_TOP_LEVEL_KEYS
    for fixed_fragment in (
        "Would a 15-minute call",
        "just let me know and I won't follow up",
        "Reply with 'unsubscribe'",
        "To opt out, click Unsubscribe",  # the default footer wording since T-529
        DEFAULT_REP.name,
        DEFAULT_REP.phone or "",
        DEFAULT_REP.company_line,
    ):
        assert fixed_fragment not in built.text


def test_payload_lists_only_the_ai_sections_of_each_step() -> None:
    """Each step lists its AI sections; greeting, call to action, signature and footer are not."""
    steps = json.loads(_build().text)["steps"]

    assert [s["name"] for s in steps["first_email"]["sections"]] == [
        "subject",
        "opening",
        "relevance",
        "proof_point",
    ]
    assert [s["name"] for s in steps["follow_up_1"]["sections"]] == ["body"]
    assert [s["name"] for s in steps["follow_up_2"]["sections"]] == ["close"]


def test_word_budget_is_the_stored_limit_minus_the_fixed_words() -> None:
    """The AI is asked for the structure's total limits minus the fixed parts' word count."""
    steps = json.loads(_build().text)["steps"]
    first = steps["first_email"]["word_limits"]
    fixed = fixed_word_count(structure_spec(1), DEFAULT_LEAD, DEFAULT_REP)

    assert (first["total_min"], first["total_max"]) == (80, 120)
    assert first["ai_min"] == 80 - fixed
    assert first["ai_max"] == 120 - fixed
    follow_up = steps["follow_up_1"]["word_limits"]
    assert follow_up["total_min"] is None
    assert follow_up["ai_min"] is None
    assert follow_up["ai_max"] == 70 - fixed_word_count(
        structure_spec(2), DEFAULT_LEAD, DEFAULT_REP
    )


def test_feedback_is_capped_after_redaction() -> None:
    """Long feedback is cut to the cap, and a phone number at the cut is removed first."""
    feedback = "x" * (FEEDBACK_MAX_CHARS - 5) + f" call {PHONE} please"

    sent = json.loads(_build(feedback=feedback).text)["feedback"]

    assert len(sent) <= FEEDBACK_MAX_CHARS
    assert "415" not in sent


@pytest.mark.parametrize("blank", [None, "", "   \n"])
def test_blank_feedback_is_sent_as_null(blank: str | None) -> None:
    """No feedback, or only whitespace, becomes null so the AI sees nothing to follow."""
    assert json.loads(_build(feedback=blank).text)["feedback"] is None


def test_redaction_count_is_zero_for_clean_input() -> None:
    """Clean data reports no redactions (the count, never the values, is what gets logged)."""
    assert _build().redaction_count == 0
