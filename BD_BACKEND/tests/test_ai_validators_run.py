"""Tests for check 9 and the aggregate run_validators on real PostgreSQL (M4-A3).

Needed because check 9 asks the eligibility service (so it needs real lead rows), and the
aggregate loads its limits, banned words and sources from the content tables: an admin's edit to
a structure or the voice must change the verdict, a retired knowledge item must stop being a
source, and a missing structure must be reported as a setup error rather than a pass. Synthetic
data only; the default structures and voice come from the real seed script.
"""

import dataclasses
import uuid

import pytest
from factories.ai import make_email, make_validation_request
from factories.compliance import make_opt_out
from factories.content import make_knowledge_item
from factories.leads import make_lead_status_flag, make_person, make_person_email
from factories.search import make_eligible_person
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.contracts import CheckStatus, ValidatorCheck
from app.ai.validators import (
    ValidatorSetupError,
    check_opt_out_and_eligibility,
    run_validators,
)
from app.campaigns.models import ValidationResult
from app.compliance.contracts import EligibilityReason
from app.content.models import (
    EmailStructure,
    EmailStructureStep,
    KnowledgeItemStatus,
    VoiceSetting,
)
from app.content.seed_defaults import seed_defaults
from app.core.clock import now


def _statuses(outcomes: list) -> dict[ValidatorCheck, CheckStatus]:
    """Map each outcome's check to its status for compact assertions."""
    return {outcome.check: outcome.status for outcome in outcomes}


def test_clean_email_for_an_eligible_lead_passes_all_nine_checks(db_session: Session) -> None:
    """Seeded defaults plus an eligible lead: nine outcomes, in enum order, all passed."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)

    outcomes = run_validators(db_session, make_validation_request(person.id))

    assert [o.check for o in outcomes] == list(ValidatorCheck)
    assert all(o.status == CheckStatus.PASSED for o in outcomes), outcomes


@pytest.mark.parametrize("step", [1, 2, 3])
def test_every_step_runs_against_its_own_seeded_structure(db_session: Session, step: int) -> None:
    """Each of the three steps is validated against the structure seeded for that step."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)

    outcomes = run_validators(
        db_session, make_validation_request(person.id, email=make_email(step))
    )

    assert all(o.status == CheckStatus.PASSED for o in outcomes), outcomes


def test_run_validators_writes_no_rows(db_session: Session) -> None:
    """The run is read only: no ValidationResult row is created (W2 stores the outcomes)."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)

    run_validators(db_session, make_validation_request(person.id))

    assert db_session.scalars(select(ValidationResult)).first() is None


def test_eligible_lead_passes_check_9(db_session: Session) -> None:
    """A lead with a verified work address and no blockers passes check 9 with no message."""
    person = make_eligible_person(db_session)

    outcome = check_opt_out_and_eligibility(db_session, person.id)

    assert outcome.status == CheckStatus.PASSED and outcome.message == ""


def test_opted_out_lead_fails_check_9(db_session: Session) -> None:
    """An active opt-out on the lead's address fails check 9 and names the reason (D-066)."""
    person = make_person(db_session)
    email = make_person_email(db_session, person=person, verification_status="verified")
    make_opt_out(db_session, email_normalized=email.normalized_address)

    outcome = check_opt_out_and_eligibility(db_session, person.id)

    assert outcome.status == CheckStatus.FAILED
    assert "opted_out" in outcome.message


def test_cooling_off_is_left_out_of_check_9_when_ignored(db_session: Session) -> None:
    """Recently contacted lead: check 9 fails on cooling_off, passes when it is ignored (T-336)."""
    person = make_person(db_session, last_contacted_at=now())
    make_person_email(db_session, person=person, verification_status="verified")

    blocked = check_opt_out_and_eligibility(db_session, person.id)
    ignored = check_opt_out_and_eligibility(
        db_session, person.id, frozenset({EligibilityReason.COOLING_OFF})
    )

    assert blocked.status == CheckStatus.FAILED and "cooling_off" in blocked.message
    assert ignored.status == CheckStatus.PASSED


def test_every_blocking_reason_is_listed_in_check_9(db_session: Session) -> None:
    """Opted out and Qualified together: one Fail whose message lists both reasons."""
    person = make_person(db_session)
    email = make_person_email(db_session, person=person, verification_status="verified")
    make_opt_out(db_session, email_normalized=email.normalized_address)
    make_lead_status_flag(db_session, person=person)

    outcome = check_opt_out_and_eligibility(db_session, person.id)

    assert outcome.status == CheckStatus.FAILED
    assert "opted_out" in outcome.message and "qualified_or_handed_off" in outcome.message


def test_unverified_email_does_not_affect_check_9(db_session: Session) -> None:
    """Only-unverified address: check 9 passes with no Warning and no Fail (T-296)."""
    person = make_person(db_session)
    make_person_email(db_session, person=person, verification_status="unverified")

    outcome = check_opt_out_and_eligibility(db_session, person.id)

    assert outcome.status == CheckStatus.PASSED
    assert outcome.message == ""


def test_missing_person_fails_check_9(db_session: Session) -> None:
    """A lead that no longer exists (for example erased, D-099) fails check 9."""
    outcome = check_opt_out_and_eligibility(db_session, uuid.uuid4())

    assert outcome.status == CheckStatus.FAILED
    assert "no longer exists" in outcome.message


def test_an_admin_edit_of_the_word_limit_changes_the_length_verdict(db_session: Session) -> None:
    """Lowering the first email's maximum words to 30 turns check 2 of a clean email to Warning."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)
    structure = db_session.scalars(
        select(EmailStructure).where(EmailStructure.step == EmailStructureStep.FIRST_EMAIL)
    ).one()
    # The database requires min_words <= max_words, so lower the minimum with the maximum.
    structure.min_words = 10
    structure.max_words = 30
    db_session.flush()

    outcomes = run_validators(db_session, make_validation_request(person.id))

    assert _statuses(outcomes)[ValidatorCheck.LENGTH_LIMITS] == CheckStatus.WARNING


def test_banned_words_come_from_the_voice(db_session: Session) -> None:
    """A word the admin adds to the voice warns check 6; the seeded default word is replaced."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)
    voice = db_session.scalars(select(VoiceSetting)).one()
    voice.banned_words = ["synergy"]
    db_session.flush()
    clean = {"opening": "Hello there.", "relevance": "We bring synergy to your CRM."}
    guarantee = {"opening": "Hello there.", "relevance": "We guarantee a tidy CRM."}

    synergy = run_validators(
        db_session, make_validation_request(person.id, email=make_email(1, ai_sections=clean))
    )
    default_word = run_validators(
        db_session, make_validation_request(person.id, email=make_email(1, ai_sections=guarantee))
    )

    assert _statuses(synergy)[ValidatorCheck.OFFERINGS_AND_BANNED_PHRASES] == CheckStatus.WARNING
    assert (
        _statuses(default_word)[ValidatorCheck.OFFERINGS_AND_BANNED_PHRASES] == CheckStatus.PASSED
    )


def test_only_approved_knowledge_items_are_claim_sources(db_session: Session) -> None:
    """A number counts as sourced from an approved item, but not from a retired one."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)
    approved = make_knowledge_item(
        db_session,
        status=KnowledgeItemStatus.APPROVED,
        approved_at=now(),
        body="Optimization projects report 40% faster reporting.",
    )
    retired = make_knowledge_item(
        db_session,
        status=KnowledgeItemStatus.RETIRED,
        approved_at=now(),
        retired_at=now(),
        body="Optimization projects report 40% faster reporting.",
    )
    email = make_email(
        1,
        ai_sections={
            "opening": "Hello there.",
            "relevance": "Teams often see 40% faster reporting.",
        },
    )

    with_approved = run_validators(
        db_session,
        make_validation_request(person.id, email=email, knowledge_item_ids=(approved.id,)),
    )
    with_retired = run_validators(
        db_session,
        make_validation_request(person.id, email=email, knowledge_item_ids=(retired.id,)),
    )

    assert _statuses(with_approved)[ValidatorCheck.SUPPORTED_CLAIMS] == CheckStatus.PASSED
    assert _statuses(with_retired)[ValidatorCheck.SUPPORTED_CLAIMS] == CheckStatus.WARNING


def test_missing_structure_is_a_setup_error(db_session: Session) -> None:
    """With no structure seeded, run_validators raises instead of passing the email."""
    person = make_eligible_person(db_session)

    with pytest.raises(ValidatorSetupError, match="No email structure"):
        run_validators(db_session, make_validation_request(person.id))


def test_unknown_step_is_a_setup_error(db_session: Session) -> None:
    """Step 4 does not exist in a three-step sequence, so the run raises ValidatorSetupError."""
    seed_defaults(db_session)
    person = make_eligible_person(db_session)

    with pytest.raises(ValidatorSetupError, match="Unknown email step"):
        run_validators(
            db_session,
            make_validation_request(person.id, email=dataclasses.replace(make_email(1), step=4)),
        )
