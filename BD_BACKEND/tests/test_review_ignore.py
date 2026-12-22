"""Tests for the per-check Ignore action on /sequences (T-347).

Needed because Ignore changes what blocks an approval: a failed, non-critical check can be
dismissed so the lead is approvable, while checks 1 and 9 can never be, the ignore survives the
approval-time re-check but not an edit, restoring puts the block back, and the campaign list still
flags the lead. A scripted fake engine stands in for the real one; all data is synthetic.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import FakeDraftingEngine, make_reviewable_sequence
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import contracts
from app.audit.models import AuditLog
from app.campaigns.models import (
    CampaignLead,
    CheckStatus,
    DraftValidationStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
    ValidationResult,
    ValidatorCheck,
)
from app.campaigns.review_api import get_review_engine
from app.config import get_settings
from app.content.models import EmailStructureStep
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

SEQUENCES_URL = "/sequences"
IGNORABLE = ValidatorCheck.FORMATTING  # check 8: neither hard-blocking check


@pytest.fixture
def engine() -> FakeDraftingEngine:
    """The scripted engine; tests make check 8 fail on every validation run."""
    fake = FakeDraftingEngine()
    fake.failing_checks.add(contracts.ValidatorCheck.FORMATTING)
    return fake


@pytest.fixture
def app(db_session: Session, engine: FakeDraftingEngine) -> Iterator[FastAPI]:
    """The real app wired to the test's session and the fake engine."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _failed_sequence(session: Session, owner: User) -> EmailSequence:
    """A sequence whose three drafts each fail check 8 only, so it needs attention."""
    sequence = make_reviewable_sequence(session, owner=owner)
    for draft in session.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)):
        result = session.scalars(
            select(ValidationResult).where(ValidationResult.draft_id == draft.id)
        ).one()
        result.check_id = IGNORABLE
        result.status = CheckStatus.FAILED
        draft.validation_status = DraftValidationStatus.FAILED
    sequence.status = SequenceStatus.NEEDS_ATTENTION
    session.flush()
    return sequence


def _first_email_result(session: Session, sequence: EmailSequence) -> ValidationResult:
    """The one stored check result of the sequence's first email."""
    draft = session.scalars(
        select(EmailDraft).where(
            EmailDraft.sequence_id == sequence.id,
            EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
        )
    ).one()
    return session.scalars(
        select(ValidationResult).where(ValidationResult.draft_id == draft.id)
    ).one()


def _ignore(client: TestClient, sequence: EmailSequence, step: int, check: str, ignored: bool):
    """PUT the ignore decision of one check of one email."""
    return client.put(
        f"{SEQUENCES_URL}/{sequence.id}/emails/{step}/checks/{check}/ignore",
        json={"ignored": ignored},
    )


def _ignore_all_steps(client: TestClient, sequence: EmailSequence) -> None:
    """Ignore check 8 on all three emails."""
    for step in (1, 2, 3):
        assert _ignore(client, sequence, step, IGNORABLE.value, True).status_code == 200


def test_ignoring_the_only_failures_makes_the_sequence_ready_and_flagged(
    db_session: Session, app: FastAPI
) -> None:
    """Ignoring check 8 on every email: status ready, ignored_count 3, checks marked ignored."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    client = _client(db_session, app, rep)

    _ignore_all_steps(client, sequence)
    detail = client.get(f"{SEQUENCES_URL}/{sequence.id}").json()

    assert detail["summary"]["status"] == "ready"
    assert detail["summary"]["ignored_count"] == 3
    check = next(c for c in detail["emails"][0]["checks"] if c["check"] == "formatting")
    assert check["ignored"] is True
    assert db_session.scalars(
        select(AuditLog).where(AuditLog.action == "sequence.check_ignored")
    ).all()


def test_one_remaining_failure_keeps_the_sequence_blocked(
    db_session: Session, app: FastAPI
) -> None:
    """Ignoring check 8 on only two emails leaves the third failed: still needs attention."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    client = _client(db_session, app, rep)

    for step in (1, 2):
        assert _ignore(client, sequence, step, IGNORABLE.value, True).status_code == 200

    summary = client.get(f"{SEQUENCES_URL}/{sequence.id}").json()["summary"]
    assert summary["status"] == "needs_attention"


@pytest.mark.parametrize("check", ["required_sections", "opt_out_and_eligibility"])
def test_hard_blocking_checks_cannot_be_ignored(
    db_session: Session, app: FastAPI, check: str
) -> None:
    """Checks 1 and 9 refuse an ignore with 422, even when they failed."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    result = _first_email_result(db_session, sequence)
    result.check_id = ValidatorCheck(check)
    result.status = CheckStatus.FAILED
    db_session.flush()

    response = _ignore(_client(db_session, app, rep), sequence, 1, check, True)

    assert response.status_code == 422
    assert db_session.get(ValidationResult, result.id).ignored_at is None


def test_a_passing_check_cannot_be_ignored(db_session: Session, app: FastAPI) -> None:
    """Only a failed check can be ignored: a passed check answers 422."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    result = _first_email_result(db_session, sequence)
    result.status = CheckStatus.PASSED
    db_session.flush()

    response = _ignore(_client(db_session, app, rep), sequence, 1, IGNORABLE.value, True)

    assert response.status_code == 422


def test_an_ignored_sequence_can_be_approved_and_the_ignore_survives_the_recheck(
    db_session: Session, app: FastAPI
) -> None:
    """Approve re-runs the checks; check 8 still fails but stays ignored, so approval succeeds."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    client = _client(db_session, app, rep)
    _ignore_all_steps(client, sequence)
    # Approval is admin-only (T-224): the rep asks, then an admin approves.
    assert client.post(f"/campaigns/sequences/{sequence.id}/request-approval").status_code == 200
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))

    response = admin.post(f"{SEQUENCES_URL}/{sequence.id}/approve")

    assert response.status_code == 200
    summary = response.json()["summary"]
    assert summary["status"] == "approved"
    assert summary["ignored_count"] == 3


def test_restoring_a_check_blocks_approval_again(db_session: Session, app: FastAPI) -> None:
    """Undo/Restore puts the failure back: the sequence needs attention again."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    client = _client(db_session, app, rep)
    _ignore_all_steps(client, sequence)

    assert _ignore(client, sequence, 2, IGNORABLE.value, False).status_code == 200

    summary = client.get(f"{SEQUENCES_URL}/{sequence.id}").json()["summary"]
    assert summary["status"] == "needs_attention"
    assert summary["ignored_count"] == 2


def test_another_rep_cannot_ignore(db_session: Session, app: FastAPI) -> None:
    """Ignore needs the edit permission and ownership: another rep gets 404."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    other_rep = make_user(db_session)

    response = _ignore(_client(db_session, app, other_rep), sequence, 1, IGNORABLE.value, True)

    assert response.status_code in (403, 404)
    assert (
        db_session.scalars(
            select(ValidationResult).where(ValidationResult.ignored_at.is_not(None))
        ).all()
        == []
    )


def test_the_campaign_lead_list_flags_an_ignored_lead(db_session: Session, app: FastAPI) -> None:
    """The campaign's lead list carries ignored_count so the screen can keep the flag."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    client = _client(db_session, app, rep)
    _ignore_all_steps(client, sequence)
    lead = db_session.get(CampaignLead, sequence.campaign_lead_id)

    items = client.get(f"/campaigns/{lead.campaign_id}/leads").json()["items"]

    assert items[0]["ignored_count"] == 3
    # T-653: every issue was ignored, so nothing is open: no warning or failure is counted.
    assert (items[0]["warning_count"], items[0]["failure_count"]) == (0, 0)


def test_the_lead_list_counts_only_open_issues_and_restoring_reopens_one(
    db_session: Session, app: FastAPI
) -> None:
    """Ignoring all failures leaves 0 open issues; restoring one gives that lead 1 failure again."""
    rep = make_user(db_session)
    sequence = _failed_sequence(db_session, rep)
    client = _client(db_session, app, rep)
    lead = db_session.get(CampaignLead, sequence.campaign_lead_id)
    _ignore_all_steps(client, sequence)

    resolved = client.get(f"/campaigns/{lead.campaign_id}/leads").json()["items"][0]
    assert (resolved["warning_count"], resolved["failure_count"]) == (0, 0)

    assert _ignore(client, sequence, 2, IGNORABLE.value, False).status_code == 200
    reopened = client.get(f"/campaigns/{lead.campaign_id}/leads").json()["items"][0]
    assert reopened["failure_count"] == 1
    assert reopened["ignored_count"] == 2
