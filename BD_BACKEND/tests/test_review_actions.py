"""Tests for approve, reject, undo, bulk approve and regenerate on /sequences (M4-B4).

Needed because these actions are the human gate (D-090, D-091): a failed check blocks approval,
the checks run again at approval time (so an opt-out since drafting blocks it), bulk approval
takes only clean sequences and says why it left the others out, undo reopens the campaign,
regenerate keeps the earlier text and goes back through the draft job, and every action writes
an audit row without email text. A scripted fake engine stands in for W1's engine; all data is
synthetic.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import (
    FakeDraftingEngine,
    RecordingSequenceQueue,
    make_campaign,
    make_reviewable_sequence,
)
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.drafting import run_draft
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    DraftValidationStatus,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import User
from app.db import get_session
from app.main import app as real_app

SEQUENCES_URL = "/sequences"


@pytest.fixture
def engine() -> FakeDraftingEngine:
    """The scripted stand-in for the drafting engine, shared by the app and the test."""
    return FakeDraftingEngine()


@pytest.fixture
def queue() -> RecordingSequenceQueue:
    """Records the regenerate jobs instead of reaching the job queue."""
    return RecordingSequenceQueue()


@pytest.fixture
def app(
    db_session: Session, engine: FakeDraftingEngine, queue: RecordingSequenceQueue
) -> Iterator[FastAPI]:
    """The real app wired to the test's session, the fake engine and the recording queue."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    real_app.dependency_overrides[get_regenerate_queue] = lambda: queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _post(client: TestClient, sequence: EmailSequence, action: str, **body: object):
    """POST an action on one sequence."""
    return client.post(f"{SEQUENCES_URL}/{sequence.id}/{action}", json=body or None)


def _status(session: Session, sequence: EmailSequence) -> SequenceStatus:
    """The sequence's current stored status."""
    session.expire_all()
    return session.get(EmailSequence, sequence.id).status


def _campaign_status(session: Session, sequence: EmailSequence) -> CampaignStatus:
    """The status of the campaign the sequence belongs to."""
    session.expire_all()
    lead = session.get(CampaignLead, session.get(EmailSequence, sequence.id).campaign_lead_id)
    return session.get(Campaign, lead.campaign_id).status


def _person_id(session: Session, sequence: EmailSequence) -> uuid.UUID:
    """The person a sequence is for."""
    return session.get(CampaignLead, sequence.campaign_lead_id).person_id


def _audit(session: Session, action: str) -> list[AuditLog]:
    """The audit rows of one action."""
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_approve_a_clean_sequence_approves_it_and_the_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """The only sequence of a campaign is approved, so the campaign is approved too (D-090)."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _post(_client(db_session, app, rep), sequence, "approve")

    assert response.status_code == 200
    assert response.json()["summary"]["status"] == "approved"
    assert _campaign_status(db_session, sequence) is CampaignStatus.APPROVED
    assert len(_audit(db_session, "sequence.approved")) == 1


def test_campaign_waits_until_every_sequence_is_decided(db_session: Session, app: FastAPI) -> None:
    """With two sequences the campaign is approved only after both are approved or rejected."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    first = make_reviewable_sequence(db_session, campaign=campaign)
    second = make_reviewable_sequence(db_session, campaign=campaign)
    client = _client(db_session, app, rep)

    _post(client, first, "approve")
    assert _campaign_status(db_session, first) is CampaignStatus.AWAITING_REVIEW
    _post(client, second, "reject")

    assert _campaign_status(db_session, first) is CampaignStatus.APPROVED


def test_a_campaign_with_every_sequence_rejected_stays_in_review(
    db_session: Session, app: FastAPI
) -> None:
    """Nothing approved means nothing to plan: the campaign stays awaiting review."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    assert _post(_client(db_session, app, rep), sequence, "reject").status_code == 200

    assert _status(db_session, sequence) is SequenceStatus.REJECTED
    assert _campaign_status(db_session, sequence) is CampaignStatus.AWAITING_REVIEW
    assert len(_audit(db_session, "sequence.rejected")) == 1


def test_a_warning_does_not_block_approval(db_session: Session, app: FastAPI) -> None:
    """A sequence whose checks end in a warning can be approved one by one (D-086)."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(
        db_session, owner=rep, draft_status=DraftValidationStatus.WARNING
    )
    for draft in db_session.scalars(
        select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)
    ):
        draft.body += " WARNME"  # the fake engine keeps answering "warning" for it

    assert _post(_client(db_session, app, rep), sequence, "approve").status_code == 200
    assert _status(db_session, sequence) is SequenceStatus.APPROVED


def test_a_failed_check_blocks_approval(db_session: Session, app: FastAPI) -> None:
    """A sequence that needs attention cannot be approved (409) and stays as it is."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(
        db_session,
        owner=rep,
        status=SequenceStatus.NEEDS_ATTENTION,
        draft_status=DraftValidationStatus.FAILED,
    )

    assert _post(_client(db_session, app, rep), sequence, "approve").status_code == 409
    assert _status(db_session, sequence) is SequenceStatus.NEEDS_ATTENTION
    assert _audit(db_session, "sequence.approved") == []


def test_the_checks_run_again_at_approval_and_an_opt_out_blocks_it(
    db_session: Session, app: FastAPI, engine: FakeDraftingEngine
) -> None:
    """A lead who became ineligible since drafting fails check 9 now: 409, results refreshed."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    engine.ineligible_person_ids.add(_person_id(db_session, sequence))

    response = _post(_client(db_session, app, rep), sequence, "approve")

    assert response.status_code == 409
    assert _status(db_session, sequence) is SequenceStatus.NEEDS_ATTENTION
    assert len(engine.validation_requests) == 3  # every email was checked again
    detail = _client(db_session, app, rep).get(f"{SEQUENCES_URL}/{sequence.id}").json()
    assert detail["emails"][0]["validation_status"] == "failed"
    assert detail["emails"][0]["checks"][-1]["check"] == "opt_out_and_eligibility"


@pytest.mark.parametrize(
    "status",
    [SequenceStatus.GENERATING, SequenceStatus.APPROVED, SequenceStatus.REJECTED],
)
def test_actions_need_an_open_sequence(
    db_session: Session, app: FastAPI, status: SequenceStatus
) -> None:
    """Approve, reject and regenerate on a generating, approved or rejected sequence give 409."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep, status=status)
    client = _client(db_session, app, rep)

    assert _post(client, sequence, "approve").status_code == 409
    assert _post(client, sequence, "reject").status_code == 409
    assert _post(client, sequence, "regenerate").status_code == 409


def test_undo_approval_reopens_the_sequence_and_the_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """Undo puts an approved sequence back to Ready and the campaign back in review."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    client = _client(db_session, app, rep)
    _post(client, sequence, "approve")

    response = _post(client, sequence, "undo-approval")

    assert response.status_code == 200
    assert _status(db_session, sequence) is SequenceStatus.READY
    assert _campaign_status(db_session, sequence) is CampaignStatus.AWAITING_REVIEW
    assert len(_audit(db_session, "sequence.approval_undone")) == 1


def test_undo_rejection_brings_a_cancelled_lead_back_to_review(
    db_session: Session, app: FastAPI
) -> None:
    """Cancel then undo: the sequence is Ready again and the undo is audited (T-351)."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    client = _client(db_session, app, rep)
    _post(client, sequence, "reject")
    assert _status(db_session, sequence) is SequenceStatus.REJECTED

    response = _post(client, sequence, "undo-rejection")

    assert response.status_code == 200
    assert _status(db_session, sequence) is SequenceStatus.READY
    assert len(_audit(db_session, "sequence.rejection_undone")) == 1


def test_undo_rejection_needs_a_cancelled_sequence(db_session: Session, app: FastAPI) -> None:
    """A sequence that was not cancelled answers 409 and nothing changes."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    assert _post(_client(db_session, app, rep), sequence, "undo-rejection").status_code == 409
    assert _status(db_session, sequence) is SequenceStatus.READY


def test_undo_rejection_keeps_a_failed_check_as_needs_attention(
    db_session: Session, app: FastAPI
) -> None:
    """A lead cancelled while a check failed comes back as Needs attention, not Ready."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(
        db_session,
        owner=rep,
        status=SequenceStatus.NEEDS_ATTENTION,
        draft_status=DraftValidationStatus.FAILED,
    )
    client = _client(db_session, app, rep)
    _post(client, sequence, "reject")

    assert _post(client, sequence, "undo-rejection").status_code == 200
    assert _status(db_session, sequence) is SequenceStatus.NEEDS_ATTENTION


def test_a_rep_still_edits_approves_rejects_and_undoes_own_sequence_but_never_anothers(
    db_session: Session, app: FastAPI
) -> None:
    """A rep reviews their own sequences end to end; another rep's look missing for every action."""
    rep = make_user(db_session)
    own = make_reviewable_sequence(db_session, owner=rep)
    rejected = make_reviewable_sequence(db_session, owner=rep)
    others = make_reviewable_sequence(db_session)  # another rep's campaign
    client = _client(db_session, app, rep)

    # Own sequence: approve, undo the approval, edit (which clears the admin sign-off), reject.
    assert _post(client, own, "approve").status_code == 200
    assert _status(db_session, own) is SequenceStatus.APPROVED
    assert _post(client, own, "undo-approval").status_code == 200
    assert _status(db_session, own) is SequenceStatus.READY
    edit = client.patch(
        f"{SEQUENCES_URL}/{own.id}/emails/1", json={"ai_sections": {"opening": "My own wording"}}
    )
    assert edit.status_code == 200
    assert _post(client, rejected, "reject").status_code == 200
    assert _status(db_session, rejected) is SequenceStatus.REJECTED

    # Another rep's sequence: every action answers 404 and nothing changes.
    other_edit = client.patch(
        f"{SEQUENCES_URL}/{others.id}/emails/1", json={"ai_sections": {"opening": "Not mine"}}
    )
    assert other_edit.status_code == 404
    for action in ("approve", "reject", "undo-approval", "regenerate"):
        assert _post(client, others, action).status_code == 404
    bulk = client.post(SEQUENCES_URL + "/bulk-approve", json={"sequence_ids": [str(others.id)]})
    assert bulk.json()["approved"] == []
    assert bulk.json()["skipped"][0]["reason"] == "not_found"
    assert client.get(f"{SEQUENCES_URL}/{others.id}").status_code == 404
    assert _status(db_session, others) is SequenceStatus.READY


def test_undo_needs_an_approved_sequence(db_session: Session, app: FastAPI) -> None:
    """Undo on a sequence that is not approved answers 409."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    assert _post(_client(db_session, app, rep), sequence, "undo-approval").status_code == 409


def test_bulk_approve_takes_ready_sequences_even_with_warnings_and_says_why_for_the_rest(
    db_session: Session, app: FastAPI
) -> None:
    """Clean and warned (non-blocking) are approved; needs-attention, foreign, unknown skipped."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.AWAITING_REVIEW)
    clean = make_reviewable_sequence(db_session, campaign=campaign)
    warned = make_reviewable_sequence(
        db_session, campaign=campaign, draft_status=DraftValidationStatus.WARNING
    )
    attention = make_reviewable_sequence(
        db_session,
        campaign=campaign,
        status=SequenceStatus.NEEDS_ATTENTION,
        draft_status=DraftValidationStatus.FAILED,
    )
    foreign = make_reviewable_sequence(db_session)
    unknown = uuid.uuid4()
    ids = [clean.id, warned.id, attention.id, foreign.id, unknown, clean.id]

    response = _client(db_session, app, rep).post(
        SEQUENCES_URL + "/bulk-approve", json={"sequence_ids": [str(i) for i in ids]}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["approved"] == [str(clean.id), str(warned.id)]
    assert {(s["sequence_id"], s["reason"]) for s in body["skipped"]} == {
        (str(attention.id), "not_ready"),
        (str(foreign.id), "not_found"),
        (str(unknown), "not_found"),
    }
    assert _status(db_session, clean) is SequenceStatus.APPROVED
    assert _status(db_session, warned) is SequenceStatus.APPROVED
    assert _status(db_session, foreign) is SequenceStatus.READY  # another rep's: untouched
    events = _audit(db_session, "sequence.bulk_approved")
    assert [e.summary for e in events] == [{"requested": 5, "approved": 2}]


def test_bulk_approve_rechecks_and_skips_a_sequence_that_is_no_longer_clean(
    db_session: Session, app: FastAPI, engine: FakeDraftingEngine
) -> None:
    """A stored-clean sequence whose re-check fails (opt-out) is skipped, not approved."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    engine.ineligible_person_ids.add(_person_id(db_session, sequence))

    body = (
        _client(db_session, app, rep)
        .post(SEQUENCES_URL + "/bulk-approve", json={"sequence_ids": [str(sequence.id)]})
        .json()
    )

    assert body["approved"] == []
    assert body["skipped"][0]["reason"] == "has_warnings_or_failures"
    assert _status(db_session, sequence) is not SequenceStatus.APPROVED


def test_bulk_approve_request_is_validated(db_session: Session, app: FastAPI) -> None:
    """An empty list is rejected with 422."""
    client = _client(db_session, app, make_user(db_session))

    assert (
        client.post(SEQUENCES_URL + "/bulk-approve", json={"sequence_ids": []}).status_code == 422
    )


def test_regenerate_keeps_the_text_and_queues_the_job_with_the_feedback(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """Regenerate stores today's text in the history, goes back to generating and queues a job."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _post(_client(db_session, app, rep), sequence, "regenerate", feedback=" shorter ")

    assert response.status_code == 200
    assert _status(db_session, sequence) is SequenceStatus.GENERATING
    assert _campaign_status(db_session, sequence) is CampaignStatus.GENERATING
    assert queue.calls == [[sequence.id]]
    assert queue.feedbacks == ["shorter"]
    draft = db_session.scalars(
        select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)
    ).first()
    assert draft.edit_history[0]["kind"] == "regenerated"
    assert draft.edit_history[0]["previous"]["body"].startswith("Hi Ada")
    events = _audit(db_session, "sequence.regenerated")
    assert [e.summary for e in events] == [{"has_feedback": True}]
    assert "shorter" not in str(events[0].summary)


def test_regenerate_feedback_is_length_limited(db_session: Session, app: FastAPI) -> None:
    """Feedback over the limit is refused with 422 and nothing is queued."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)

    response = _post(_client(db_session, app, rep), sequence, "regenerate", feedback="x" * 501)

    assert response.status_code == 422
    assert _status(db_session, sequence) is SequenceStatus.READY


def test_the_draft_job_carries_history_and_feedback_through_a_regenerate(
    db_session: Session, app: FastAPI
) -> None:
    """The job replaces the drafts, keeps each step's history, passes the feedback and finishes."""
    rep = make_user(db_session)
    sequence = make_reviewable_sequence(db_session, owner=rep)
    _post(_client(db_session, app, rep), sequence, "regenerate", feedback="more direct")
    drafting_engine = FakeDraftingEngine()

    status = run_draft(db_session, sequence.id, drafting_engine, "more direct")

    assert status is SequenceStatus.READY
    assert drafting_engine.draft_requests[0].feedback == "more direct"
    drafts = db_session.scalars(
        select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)
    ).all()
    assert len(drafts) == 3
    assert all(d.edit_history and d.edit_history[0]["kind"] == "regenerated" for d in drafts)
    assert _campaign_status(db_session, sequence) is CampaignStatus.AWAITING_REVIEW
