"""Tests for the engine wiring and the keyless sample engine on a real PostgreSQL (M4-B6, step I1).

Needed because the wiring decides which engine every draft job and review action uses: the real
one with a Gemini key, the sample engine only in development without a key, and never a stand-in
in any other environment (a missing key must show as "AI unavailable", D-062). The end-to-end
tests run the real composer and the nine real validators through the sample engine, from a
generating sequence to an approved one, with no network call. Users and leads are synthetic.
"""

import pytest
from factories.campaigns import make_campaign, make_campaign_lead, make_email_sequence
from factories.core import make_user
from factories.search import make_eligible_person
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.adapter import AiUnavailableError
from app.ai.contracts import DraftRequest, LeadFacts, RepSignature
from app.ai.engine import AiDraftingEngine
from app.campaigns import review, wiring
from app.campaigns.drafting import run_draft
from app.campaigns.models import (
    CampaignStatus,
    CheckStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
    ValidationResult,
)
from app.campaigns.sample_engine import SAMPLE_NOTE, SampleDraftingEngine
from app.config import Settings
from app.content.seed_defaults import seed_defaults
from app.core.models import UserRole

DATABASE_URL = "postgresql+psycopg://x:y@localhost/z"
LEAD = LeadFacts(
    first_name="Jane",
    job_title="CTO",
    seniority=None,
    department=None,
    location=None,
    company_name="Acme Corp",
    industry="Software",
    employee_count=120,
    technologies=(),
    funding_stage=None,
)
REP = RepSignature(name="Rep One", title=None, company_line="Alphaleo", phone=None)


def _use_settings(monkeypatch: pytest.MonkeyPatch, **fields: object) -> None:
    """Make the wiring read these settings instead of the environment.

    The key defaults to None on purpose: otherwise a GROQ_API_KEY in the developer's
    environment (docker-compose passes it through) would select the real engine and the
    "keyless" tests would call Groq, which tests must never do.
    """
    fields.setdefault("groq_api_key", None)
    settings = Settings(database_url=DATABASE_URL, **fields)
    monkeypatch.setattr(wiring, "get_settings", lambda: settings)


def test_a_key_gives_the_real_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a Groq key set, the real engine is used, in development too."""
    _use_settings(monkeypatch, groq_api_key=SecretStr("synthetic-key"))

    assert type(wiring.get_drafting_engine()) is AiDraftingEngine


def test_development_without_a_key_gives_the_sample_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No key and APP_ENV=development: the keyless sample engine (an empty key counts as none)."""
    for key in (None, SecretStr("")):
        _use_settings(monkeypatch, app_env="development", groq_api_key=key)

        assert isinstance(wiring.get_drafting_engine(), SampleDraftingEngine)


def test_other_environments_without_a_key_never_get_a_stand_in(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outside development a missing key means "AI unavailable": the real engine, which refuses."""
    _use_settings(monkeypatch, app_env="staging", groq_api_key=None)
    engine = wiring.get_drafting_engine()

    assert type(engine) is AiDraftingEngine
    with pytest.raises(AiUnavailableError):
        engine.draft_sequence(db_session, DraftRequest(lead=LEAD, rep=REP))


def test_sample_engine_builds_three_composed_emails_and_labels_them(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sample emails come from the real composer (fixed parts included) and say they are samples."""
    seed_defaults(db_session)
    _use_settings(monkeypatch, app_env="development")
    engine = wiring.get_drafting_engine()

    sequence = engine.draft_sequence(db_session, DraftRequest(lead=LEAD, rep=REP))

    assert [email.step for email in sequence.emails] == [1, 2, 3]
    assert sequence.knowledge_item_ids == ()
    assert sequence.guidance.voice_tone == "Sample draft (no AI key)"
    assert sequence.emails[0].subject == "An idea for Acme Corp"
    assert sequence.emails[0].body.startswith(
        "Hi Jane,"
    )  # the fixed greeting of the real structure
    assert all(SAMPLE_NOTE in email.body for email in sequence.emails)


def test_sample_engine_keeps_the_composer_refusal_for_fixed_sections(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Editing a fixed section through the sample engine is refused like through the real one."""
    seed_defaults(db_session)
    _use_settings(monkeypatch, app_env="development")

    with pytest.raises(ValueError, match="signature"):
        wiring.get_drafting_engine().render_email(db_session, 1, {"signature": "Evil"}, LEAD, REP)


def test_the_whole_flow_runs_without_a_key_from_generating_to_approved(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Draft job then review: three drafts stored, campaign awaits review, then it is approved."""
    seed_defaults(db_session)
    _use_settings(monkeypatch, app_env="development")
    engine = wiring.get_drafting_engine()
    owner = make_user(db_session)
    campaign = make_campaign(db_session, owner=owner, status=CampaignStatus.GENERATING)
    # An eligible lead with a usable email, so the real eligibility re-check (check 9) passes.
    lead = make_campaign_lead(
        db_session, campaign=campaign, person=make_eligible_person(db_session)
    )
    sequence = make_email_sequence(db_session, campaign_lead=lead)
    db_session.commit()  # as the draft job's own session sees committed rows

    status = run_draft(db_session, sequence.id, engine)

    not_passed = [
        (result.check_id.value, result.status.value, result.message)
        for result in db_session.scalars(select(ValidationResult))
        if result.status is not CheckStatus.PASSED
    ]
    assert status is SequenceStatus.READY, not_passed
    drafts = db_session.scalars(
        select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)
    ).all()
    assert len(drafts) == 3
    assert db_session.get(type(campaign), campaign.id).status is CampaignStatus.AWAITING_REVIEW

    # The rep may approve only after an admin signed off the drafts (T-211).
    admin = make_user(db_session, role=UserRole.ADMIN)
    review.approve_drafts(db_session, admin, campaign.id)
    detail = review.approve_sequence(db_session, owner, sequence.id, engine)

    assert detail.summary.status is SequenceStatus.APPROVED
    assert db_session.get(EmailSequence, sequence.id).status is SequenceStatus.APPROVED
    assert db_session.get(type(campaign), campaign.id).status is CampaignStatus.APPROVED
