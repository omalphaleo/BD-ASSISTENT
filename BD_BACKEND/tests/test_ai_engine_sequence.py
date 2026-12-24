"""Tests for the drafting engine on real PostgreSQL, with the scripted FakeProvider (M4-A4).

Needed because the engine joins everything M4 built: seeded structures and guidance, knowledge
retrieval, the privacy-safe payload, one guarded AI call, the composer and the nine validators.
These tests prove the whole path with no live provider: three composed emails that pass every
check, only approved knowledge reaching the AI, no contact detail in what is sent, fixed text that
cannot be rewritten, and an outage that raises AiUnavailableError and writes nothing. Synthetic
data only; defaults come from the real seed script.
"""

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from factories.ai import (
    CLEAN_AI_SECTIONS,
    CLEAN_SUBJECT,
    DEFAULT_LEAD,
    DEFAULT_REP,
    make_email,
    make_validation_request,
)
from factories.content import make_knowledge_embedding, make_knowledge_item
from factories.core import make_setting
from factories.search import make_eligible_person
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.adapter import AiInvalidOutputError, AiUnavailableError, GenerationTask
from app.ai.contracts import CheckStatus, DraftRequest, ValidatorCheck
from app.ai.drafting import (
    DEFAULT_DRAFT_MODEL,
    PROMPT_VERSION,
    read_draft_max_concurrency,
    read_draft_model,
)
from app.ai.engine import AiDraftingEngine
from app.ai.fake import FakeEmbeddingProvider, FakeProvider, timeout_error
from app.ai.resilience import DEFAULT_DRAFT_MAX_CONCURRENCY, DraftCallGuard
from app.ai.validators import ValidatorSetupError
from app.campaigns.models import EmailSequence
from app.config import Settings
from app.content.knowledge import DEFAULT_EMBEDDING_MODEL
from app.content.models import EMBEDDING_DIMENSION, KnowledgeItemStatus, KnowledgeItemType
from app.content.seed_defaults import seed_defaults
from app.core.clock import now

SETTINGS = Settings(database_url="postgresql+psycopg://x:y@localhost/z", ai_max_retries=1)
REQUEST = DraftRequest(lead=DEFAULT_LEAD, rep=DEFAULT_REP)
# Fake contact details used by the end-to-end privacy test.
DIRTY = "mail jane.doe@example.com or +1 (415) 555-0199 or https://www.linkedin.com/in/jane-doe"


def _model_answer() -> dict[str, Any]:
    """The model answer that, composed, equals the clean reference emails of the factories."""
    return {
        "first_email": {"subject": CLEAN_SUBJECT, **CLEAN_AI_SECTIONS[1], "proof_point": None},
        "follow_up_1": dict(CLEAN_AI_SECTIONS[2]),
        "follow_up_2": dict(CLEAN_AI_SECTIONS[3]),
    }


def _axis(position: int) -> list[float]:
    """A unit vector with a single 1.0; vectors on different axes have similarity 0."""
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[position] = 1.0
    return vector


def _engine(
    provider: FakeProvider | None = None, embedder: FakeEmbeddingProvider | None = None
) -> AiDraftingEngine:
    """An engine on the fake provider and the fake embedder (the lead query sits on axis 0, so an
    item stored on axis 0 has similarity 1), a fresh breaker and no real waiting."""
    return AiDraftingEngine(
        provider=provider or FakeProvider([_model_answer()]),
        embedding_provider=embedder or FakeEmbeddingProvider(default_vector=_axis(0)),
        settings=SETTINGS,
        guard=DraftCallGuard(),
        sleep=lambda _seconds: None,
    )


def _approved_item(
    db: Session,
    body: str,
    *,
    item_type: KnowledgeItemType = KnowledgeItemType.SOLUTION,
    axis: int = 0,
) -> Any:
    """An approved knowledge item with a current vector on `axis`, so retrieval may rank it."""
    item = make_knowledge_item(
        db,
        status=KnowledgeItemStatus.APPROVED,
        approved_at=now(),
        body=body,
        type=item_type,
        content_hash=hashlib.sha256(body.encode()).hexdigest(),
    )
    make_knowledge_embedding(
        db, item=item, embedding=_axis(axis), model_name=DEFAULT_EMBEDDING_MODEL
    )
    return item


# --- draft_sequence ---


def test_draft_sequence_returns_three_composed_emails_that_pass_every_check(
    db_session: Session,
) -> None:
    """Seeded defaults, a clean model answer: three emails in step order, nine passes each."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)
    engine = _engine()

    sequence = engine.draft_sequence(db_session, REQUEST)

    assert [email.step for email in sequence.emails] == [1, 2, 3]
    assert sequence.emails[0].subject == CLEAN_SUBJECT
    assert sequence.emails[1].subject == ""
    assert sequence.emails[2].subject == ""
    assert sequence.emails[0].body == make_email(1).body
    for email in sequence.emails:
        outcomes = engine.validate_email(
            db_session, make_validation_request(person.id, email=email)
        )
        assert [o.check for o in outcomes] == list(ValidatorCheck)
        assert all(o.status == CheckStatus.PASSED for o in outcomes), outcomes


def test_draft_sequence_reports_the_guidance_that_applied(db_session: Session) -> None:
    """A 250-person manufacturer gets the voice tone, Mid-market and Manufacturing guidance."""
    seed_defaults(db_session)

    sequence = _engine().draft_sequence(db_session, REQUEST)

    assert sequence.guidance.voice_tone == "Clear, practical, peer-to-peer."
    assert sequence.guidance.size_profile == "Mid-market"
    assert sequence.guidance.industry_profile == "Manufacturing"


def test_only_approved_embedded_knowledge_reaches_the_ai(db_session: Session) -> None:
    """The payload holds the approved item and its ID is returned; drafts and retired are absent."""
    seed_defaults(db_session)
    approved = _approved_item(db_session, "APPROVED-BODY-TEXT")
    make_knowledge_item(db_session, body="DRAFT-BODY-TEXT")
    make_knowledge_item(
        db_session,
        body="RETIRED-BODY-TEXT",
        status=KnowledgeItemStatus.RETIRED,
        approved_at=now(),
        retired_at=now(),
    )
    provider = FakeProvider([_model_answer()])

    sequence = _engine(provider).draft_sequence(db_session, REQUEST)

    sent = provider.calls[0].user_content
    assert "APPROVED-BODY-TEXT" in sent
    assert "DRAFT-BODY-TEXT" not in sent
    assert "RETIRED-BODY-TEXT" not in sent
    assert sequence.knowledge_item_ids == (approved.id,)


def test_no_contact_detail_is_sent_even_from_free_text_and_feedback(db_session: Session) -> None:
    """A messy job title and the rep's feedback are cleaned before the provider is called."""
    seed_defaults(db_session)
    provider = FakeProvider([_model_answer()])
    lead = dataclasses.replace(DEFAULT_LEAD, job_title=DIRTY)

    _engine(provider).draft_sequence(
        db_session, DraftRequest(lead=lead, rep=DEFAULT_REP, feedback=DIRTY)
    )

    sent = provider.calls[0].user_content
    for fragment in ("jane.doe@example.com", "555-0199", "415", "linkedin.com", "jane-doe"):
        assert fragment not in sent, fragment


def test_the_rep_signature_and_fixed_text_are_never_sent(db_session: Session) -> None:
    """The rep's name and phone and the fixed wording stay on the server."""
    seed_defaults(db_session)
    provider = FakeProvider([_model_answer()])

    _engine(provider).draft_sequence(db_session, REQUEST)

    sent = provider.calls[0].user_content
    for fragment in (DEFAULT_REP.name, DEFAULT_REP.phone or "x", "Would a 15-minute call"):
        assert fragment not in sent


def test_feedback_reaches_the_ai_as_data(db_session: Session) -> None:
    """Regenerate guidance is sent in the payload's feedback field."""
    seed_defaults(db_session)
    provider = FakeProvider([_model_answer()])

    _engine(provider).draft_sequence(
        db_session, DraftRequest(lead=DEFAULT_LEAD, rep=DEFAULT_REP, feedback="Make it shorter")
    )

    assert json.loads(provider.calls[0].user_content)["feedback"] == "Make it shorter"


def test_an_outage_raises_ai_unavailable_and_writes_nothing(db_session: Session) -> None:
    """A provider outage leaves the sequence retryable: the error is raised, no row is written."""
    seed_defaults(db_session)
    provider = FakeProvider([timeout_error()])

    with pytest.raises(AiUnavailableError):
        _engine(provider).draft_sequence(db_session, REQUEST)

    assert db_session.scalar(select(func.count()).select_from(EmailSequence)) == 0


def test_a_missing_api_key_is_ai_unavailable_before_any_work(db_session: Session) -> None:
    """With no provider and no GROQ_API_KEY the engine raises AiUnavailableError."""
    engine = AiDraftingEngine(settings=SETTINGS.model_copy(update={"groq_api_key": None}))

    with pytest.raises(AiUnavailableError):
        engine.draft_sequence(db_session, REQUEST)


def test_unseeded_structures_are_a_setup_error_and_no_ai_call_is_made(db_session: Session) -> None:
    """Without the seeded structures the engine reports a setup error and never calls the AI."""
    provider = FakeProvider([_model_answer()])

    with pytest.raises(ValidatorSetupError):
        _engine(provider).draft_sequence(db_session, REQUEST)

    assert provider.calls == []


def test_the_model_comes_from_the_setting_row_or_the_default(db_session: Session) -> None:
    """`ai.draft_model` is used when present; otherwise the code default."""
    seed_defaults(db_session)
    default_provider = FakeProvider([_model_answer()])
    _engine(default_provider).draft_sequence(db_session, REQUEST)
    make_setting(db_session, key="ai.draft_model", value="custom-draft-model")
    custom_provider = FakeProvider([_model_answer()])

    _engine(custom_provider).draft_sequence(db_session, REQUEST)

    assert default_provider.calls[0].model == DEFAULT_DRAFT_MODEL
    assert custom_provider.calls[0].model == "custom-draft-model"


# --- settings readers ---


@pytest.mark.parametrize("value", [None, "", "   ", 5, ["x"], True])
def test_an_unusable_draft_model_setting_falls_back_to_the_default(
    db_session: Session, value: object
) -> None:
    """A missing, blank or non-text model setting never breaks drafting."""
    if value is not None:
        make_setting(db_session, key="ai.draft_model", value=value)

    assert read_draft_model(db_session) == DEFAULT_DRAFT_MODEL


@pytest.mark.parametrize(
    ("value", "expected"),
    [(5, 5), (1, 1), (0, DEFAULT_DRAFT_MAX_CONCURRENCY), (-2, DEFAULT_DRAFT_MAX_CONCURRENCY)]
    + [(True, DEFAULT_DRAFT_MAX_CONCURRENCY), ("3", DEFAULT_DRAFT_MAX_CONCURRENCY)],
)
def test_the_concurrency_setting_accepts_only_a_positive_integer(
    db_session: Session, value: object, expected: int
) -> None:
    """A positive whole number is used; anything else gives the default cap."""
    make_setting(db_session, key="ai.draft_max_concurrency", value=value)

    assert read_draft_max_concurrency(db_session) == expected


def test_the_concurrency_setting_defaults_when_absent(db_session: Session) -> None:
    """With no row the default cap applies."""
    assert read_draft_max_concurrency(db_session) == DEFAULT_DRAFT_MAX_CONCURRENCY


# --- render_email ---


def test_render_email_rebuilds_the_body_from_edited_ai_sections(db_session: Session) -> None:
    """An edited section appears in the new body and the fixed sections are intact."""
    seed_defaults(db_session)
    edited = {"subject": "A better subject", **CLEAN_AI_SECTIONS[1], "opening": "Edited opening."}

    email = _engine().render_email(db_session, 1, edited, DEFAULT_LEAD, DEFAULT_REP)

    assert email.subject == "A better subject"
    assert "Edited opening." in email.body
    assert email.body.startswith("Hi Priya,")
    assert "unsubscribe" in email.body.lower()


def test_render_email_refuses_a_crafted_edit_of_a_fixed_section(db_session: Session) -> None:
    """Naming a fixed section raises ValueError, so a tampered request cannot change it."""
    seed_defaults(db_session)
    crafted = {**CLEAN_AI_SECTIONS[1], "footer": "No opt-out here"}

    with pytest.raises(ValueError, match="footer"):
        _engine().render_email(db_session, 1, crafted, DEFAULT_LEAD, DEFAULT_REP)


def test_render_email_rejects_an_unknown_step(db_session: Session) -> None:
    """Only steps 1 to 3 exist; anything else is a setup error."""
    seed_defaults(db_session)

    with pytest.raises(ValidatorSetupError):
        _engine().render_email(db_session, 4, {}, DEFAULT_LEAD, DEFAULT_REP)


# --- validate_email ---


def test_validate_email_fails_an_email_whose_fixed_text_was_changed(db_session: Session) -> None:
    """Delegation to the validators: a footer altered after rendering fails check 1."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)
    clean = make_email(1)
    # The default footer says "To opt out, click Unsubscribe." (T-529), with a capital U.
    tampered = dataclasses.replace(clean, body=clean.body.replace("Unsubscribe", "stay"))
    assert tampered.body != clean.body

    outcomes = _engine().validate_email(
        db_session, make_validation_request(person.id, email=tampered)
    )

    statuses = {o.check: o.status for o in outcomes}
    assert statuses[ValidatorCheck.REQUIRED_SECTIONS] == CheckStatus.FAILED


# --- knowledge selection and used items (T-618) ---

PROOF_TEXT = "Our approved overview applies to manufacturers like you."


def _answer_with_proof(used: list[str]) -> dict[str, Any]:
    """The clean model answer with a proof point written and `used` reported as the used ids."""
    answer = _model_answer()
    answer["first_email"]["proof_point"] = PROOF_TEXT
    answer["used_knowledge_item_ids"] = used
    return answer


def test_the_prompt_version_is_five_and_registered_in_prompt_md() -> None:
    """The drafting prompt is EMAIL_DRAFT_SEQUENCE@5 and PROMPT.md has its entry."""
    assert PROMPT_VERSION == 5
    # PROMPT.md is in the repository root. The backend container mounts only BD_BACKEND, so the
    # registry check runs only where the file is reachable.
    parents = Path(__file__).resolve().parents
    registry_file = parents[2] / "PROMPT.md" if len(parents) > 2 else None
    if registry_file is None or not registry_file.is_file():
        pytest.skip("PROMPT.md is not reachable here (only BD_BACKEND is mounted)")
    assert "### EMAIL_DRAFT_SEQUENCE v5" in registry_file.read_text(encoding="utf-8")


def test_the_payload_carries_roles_and_never_the_similarity_score(db_session: Session) -> None:
    """A solution is sent as role offering, a case study as role proof; no score is sent."""
    seed_defaults(db_session)
    offering = _approved_item(db_session, "OFFERING-BODY")
    proof = _approved_item(db_session, "PROOF-BODY", item_type=KnowledgeItemType.CASE_STUDY)
    provider = FakeProvider([_model_answer()])

    sequence = _engine(provider).draft_sequence(db_session, REQUEST)

    sent = json.loads(provider.calls[0].user_content)["knowledge_items"]
    assert {item["id"]: item["role"] for item in sent} == {
        str(offering.id): "offering",
        str(proof.id): "proof",
    }
    assert "similarity" not in provider.calls[0].user_content
    assert set(sequence.knowledge_item_ids) == {offering.id, proof.id}


def test_an_item_below_the_threshold_is_not_supplied(db_session: Session) -> None:
    """An approved item on another axis has similarity 0: nothing is supplied or sent."""
    seed_defaults(db_session)
    _approved_item(db_session, "FAR-AWAY-BODY", axis=5)
    provider = FakeProvider([_model_answer()])

    sequence = _engine(provider).draft_sequence(db_session, REQUEST)

    assert sequence.knowledge_item_ids == ()
    assert json.loads(provider.calls[0].user_content)["knowledge_items"] == []
    assert "FAR-AWAY-BODY" not in provider.calls[0].user_content


def test_a_failed_query_embedding_supplies_nothing_and_the_draft_completes(
    db_session: Session,
) -> None:
    """With the embedder down, no item is sent (no "newest" fallback) and three emails come back."""
    seed_defaults(db_session)
    _approved_item(db_session, "APPROVED-BODY-TEXT")
    provider = FakeProvider([_model_answer()])
    embedder = FakeEmbeddingProvider(failures=[timeout_error()] * 10)

    sequence = _engine(provider, embedder).draft_sequence(db_session, REQUEST)

    assert len(sequence.emails) == 3
    assert sequence.knowledge_item_ids == ()
    assert "APPROVED-BODY-TEXT" not in provider.calls[0].user_content


def test_used_items_are_reported_as_a_subset_of_the_supplied_ones(db_session: Session) -> None:
    """The ids the model lists as used come back, and are never in addition to the supplied."""
    seed_defaults(db_session)
    proof = _approved_item(db_session, "PROOF-BODY", item_type=KnowledgeItemType.CASE_STUDY)
    answer = _answer_with_proof([str(proof.id), str(proof.id)])

    sequence = _engine(FakeProvider([answer])).draft_sequence(db_session, REQUEST)

    assert sequence.used_knowledge_item_ids == (proof.id,)
    assert set(sequence.used_knowledge_item_ids) <= set(sequence.knowledge_item_ids)
    assert PROOF_TEXT in sequence.emails[0].body


def test_no_used_ids_when_the_model_reports_none(db_session: Session) -> None:
    """An answer without the field means none used: an empty tuple."""
    seed_defaults(db_session)
    _approved_item(db_session, "OFFERING-BODY")

    sequence = _engine().draft_sequence(db_session, REQUEST)

    assert sequence.used_knowledge_item_ids == ()


def test_a_used_id_that_was_not_supplied_is_an_invalid_output(db_session: Session) -> None:
    """The model names an item that was never supplied: AiInvalidOutputError, nothing returned."""
    seed_defaults(db_session)
    answer = _model_answer()
    answer["used_knowledge_item_ids"] = ["6f1c1b0e-0000-4000-8000-000000000000"]

    with pytest.raises(AiInvalidOutputError):
        _engine(FakeProvider([answer])).draft_sequence(db_session, REQUEST)


def test_a_proof_point_with_an_empty_used_list_is_an_invalid_output(db_session: Session) -> None:
    """Proof text with an empty used list fails, even when a proof item was supplied."""
    seed_defaults(db_session)
    _approved_item(db_session, "PROOF-BODY", item_type=KnowledgeItemType.CASE_STUDY)

    with pytest.raises(AiInvalidOutputError):
        _engine(FakeProvider([_answer_with_proof([])])).draft_sequence(db_session, REQUEST)


def test_a_proof_point_with_no_supplied_proof_item_is_an_invalid_output(
    db_session: Session,
) -> None:
    """Proof text written when nothing was supplied fails: the section must be left out."""
    seed_defaults(db_session)

    with pytest.raises(AiInvalidOutputError):
        _engine(FakeProvider([_answer_with_proof([])])).draft_sequence(db_session, REQUEST)


def test_a_proof_point_backed_only_by_an_offering_item_is_an_invalid_output(
    db_session: Session,
) -> None:
    """Listing only an offering item as used does not back a proof point."""
    seed_defaults(db_session)
    offering = _approved_item(db_session, "OFFERING-BODY")

    with pytest.raises(AiInvalidOutputError):
        _engine(FakeProvider([_answer_with_proof([str(offering.id)])])).draft_sequence(
            db_session, REQUEST
        )


class _LocalProvider(FakeProvider):
    """The fake with `model_override`, which is how the engine recognises a local model."""

    model_override = "local-model"


def test_local_model_is_retried_with_feedback_and_flagged(db_session: Session) -> None:
    """An unsupported statement: three drafts, feedback from the second on, flagged for review."""
    seed_defaults(db_session)
    answer = _model_answer()
    answer["follow_up_2"] = {"close": "We've seen similar teams do this."}
    provider = _LocalProvider([answer])

    sequence = _engine(provider).draft_sequence(db_session, REQUEST)

    assert sequence.draft_attempts == 3
    assert any(step == 3 for step, _ in sequence.review_flags)
    first, second = (json.loads(call.user_content) for call in provider.calls[:2])
    assert first["feedback"] is None
    assert "similar teams" in second["feedback"]
    assert first["guidance"].keys() == {"angle", "avoid"}
    assert provider.calls[0].options.task == GenerationTask.EMAIL_SEQUENCE_DRAFT


def test_hosted_model_is_drafted_once_without_local_checks(db_session: Session) -> None:
    """A hosted provider keeps the single draft and the full guidance."""
    seed_defaults(db_session)
    provider = FakeProvider([_model_answer()])

    sequence = _engine(provider).draft_sequence(db_session, REQUEST)

    assert (sequence.draft_attempts, len(provider.calls)) == (0, 1)
    assert "pain_points" in json.loads(provider.calls[0].user_content)["guidance"]
