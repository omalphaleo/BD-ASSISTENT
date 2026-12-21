"""Tests for the /knowledge-candidates endpoints on a real PostgreSQL (T-607).

Needed because the admin's review is the only way a proof point becomes usable: only survivors of
the filters are listed (hidden ones on request, with a reason, and can be rescued), approving
creates an approved case_study knowledge item and queues the embedding job, an edit is saved
before approval, a decision is one time, bulk actions skip stale rows instead of failing, a rep
cannot write, and audit rows hold ids and flags, never the candidate text. Synthetic users, rows
and queue recorders; no AI is called.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.knowledge_sources import CHUNK_TEXT, make_candidate, make_chunk, make_source
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.content.knowledge_api import get_embedding_queue
from app.content.models import (
    AutoRejectReason,
    CandidateReviewState,
    CandidateVerdict,
    KnowledgeItem,
    KnowledgeItemStatus,
    KnowledgeItemType,
)
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

CANDIDATES = "/knowledge-candidates"
SECRET_TEXT = "confidential-pricing-wording"


class QueueRecorder:
    """Stands in for the Procrastinate queue: remembers which ids were queued."""

    def __init__(self) -> None:
        self.queued: list[uuid.UUID] = []

    def __call__(self, queued_id: uuid.UUID) -> bool:
        self.queued.append(queued_id)
        return True


@pytest.fixture
def embedding_queue() -> QueueRecorder:
    """Recorder for the embedding job queue."""
    return QueueRecorder()


@pytest.fixture
def app(db_session: Session, embedding_queue: QueueRecorder) -> Iterator[FastAPI]:
    """The real app wired to the rolled-back session and the embedding queue recorder."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_embedding_queue] = lambda: embedding_queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _admin(session: Session, app: FastAPI) -> TestClient:
    """A client signed in as a new admin."""
    return _client(session, app, make_user(session, role=UserRole.ADMIN))


def _audit(session: Session, action: str) -> list[AuditLog]:
    """Every audit row of one action, oldest first."""
    return list(
        session.scalars(
            select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.occurred_at)
        )
    )


def _item_count(session: Session) -> int:
    """How many knowledge items exist."""
    return session.scalar(select(func.count()).select_from(KnowledgeItem)) or 0


# --- Listing ----------------------------------------------------------------------------


def test_the_list_shows_only_survivors_with_their_source_text(
    db_session: Session, app: FastAPI
) -> None:
    """Default list: candidates waiting for review, each with its chunk text and source name."""
    source = make_source(db_session, name="Case studies.pdf")
    chunk = make_chunk(db_session, source, location="Results - page 2")
    shown = make_candidate(db_session, source=source, chunk=chunk)
    make_candidate(db_session, source=source, verdict=CandidateVerdict.AUTO_REJECTED)
    make_candidate(db_session, source=source, review_state=CandidateReviewState.REJECTED)
    make_candidate(db_session, source=source, review_state=CandidateReviewState.RETIRED)

    body = _admin(db_session, app).get(CANDIDATES).json()

    assert body["total"] == 1
    (entry,) = body["items"]
    assert entry["id"] == str(shown.id) and entry["text"] == shown.text
    assert entry["source_name"] == "Case studies.pdf"
    assert entry["source_text"] == CHUNK_TEXT and entry["source_location"] == "Results - page 2"
    assert entry["auto_reason"] is None and entry["knowledge_item_id"] is None


def test_hidden_candidates_are_listed_on_request_with_a_readable_reason(
    db_session: Session, app: FastAPI
) -> None:
    """verdict=auto_rejected lists the hidden ones with their reason and its wording."""
    source = make_source(db_session)
    hidden = make_candidate(
        db_session,
        source=source,
        verdict=CandidateVerdict.AUTO_REJECTED,
        auto_reason=AutoRejectReason.NOT_IN_SOURCE,
    )
    make_candidate(db_session, source=source)

    body = _admin(db_session, app).get(CANDIDATES, params={"verdict": "auto_rejected"}).json()

    assert [entry["id"] for entry in body["items"]] == [str(hidden.id)]
    assert body["items"][0]["auto_reason"] == "not_in_source"
    assert body["items"][0]["auto_reason_label"] == "Not in source"


def test_the_list_can_be_filtered_by_source(db_session: Session, app: FastAPI) -> None:
    """source_id limits the list to one source."""
    first, second = make_source(db_session), make_source(db_session)
    make_candidate(db_session, source=first)
    wanted = make_candidate(db_session, source=second)

    body = _admin(db_session, app).get(CANDIDATES, params={"source_id": str(second.id)}).json()

    assert [entry["id"] for entry in body["items"]] == [str(wanted.id)]


def test_a_rep_can_read_candidates_but_not_decide(
    db_session: Session, app: FastAPI, embedding_queue: QueueRecorder
) -> None:
    """D-113: every role reads; a rep gets 403 on every write and nothing changes."""
    candidate = make_candidate(db_session)
    rep = _client(db_session, app, make_user(db_session, role=UserRole.REP))

    assert rep.get(CANDIDATES).status_code == 200
    assert rep.get(f"{CANDIDATES}/{candidate.id}").status_code == 200
    for action in ("approve", "reject", "rescue"):
        assert rep.post(f"{CANDIDATES}/{candidate.id}/{action}").status_code == 403
    body = {"ids": [str(candidate.id)]}
    assert rep.post(f"{CANDIDATES}/bulk-approve", json=body).status_code == 403
    assert rep.post(f"{CANDIDATES}/bulk-reject", json=body).status_code == 403
    db_session.refresh(candidate)
    assert candidate.review_state is CandidateReviewState.PENDING
    assert _item_count(db_session) == 0 and embedding_queue.queued == []


# --- Approve ----------------------------------------------------------------------------


def test_approve_creates_an_approved_case_study_and_queues_the_embedding(
    db_session: Session, app: FastAPI, embedding_queue: QueueRecorder
) -> None:
    """Approval: an approved case_study item with the candidate text, linked back and queued."""
    candidate = make_candidate(db_session, text="Acme Test Co cut reporting time by 40%.")

    response = _admin(db_session, app).post(f"{CANDIDATES}/{candidate.id}/approve")

    assert response.status_code == 200
    body = response.json()
    assert body["review_state"] == "approved" and body["knowledge_item_id"] is not None
    item = db_session.get(KnowledgeItem, uuid.UUID(body["knowledge_item_id"]))
    assert item is not None
    assert item.type is KnowledgeItemType.CASE_STUDY  # reuses the existing type and CHECK
    assert item.status is KnowledgeItemStatus.APPROVED and item.approved_at is not None
    assert item.body == "Acme Test Co cut reporting time by 40%."
    assert item.size_tags == [] and item.industry_tags == []
    assert embedding_queue.queued == [item.id]


def test_edit_and_approve_saves_the_edit_but_keeps_the_original_hash(
    db_session: Session, app: FastAPI
) -> None:
    """An edited text becomes the item body; the candidate keeps the AI's hash (the memory key)."""
    candidate = make_candidate(db_session, text="Acme Test Co cut reporting time by 40%.")
    original_hash = candidate.content_hash

    response = _admin(db_session, app).post(
        f"{CANDIDATES}/{candidate.id}/approve",
        json={"text": "  Acme Test Co cut manual reporting time by 40% for 1,200 users.  "},
    )

    assert response.status_code == 200
    edited = "Acme Test Co cut manual reporting time by 40% for 1,200 users."
    assert response.json()["text"] == edited
    db_session.refresh(candidate)
    assert candidate.text == edited and candidate.content_hash == original_hash
    item = db_session.get(KnowledgeItem, candidate.knowledge_item_id)
    assert item is not None and item.body == edited
    (row,) = _audit(db_session, "kb_candidate.approved")
    assert row.summary is not None and row.summary["edited"] is True


@pytest.mark.parametrize("text", ["too short", "x" * 601])
def test_an_edit_outside_the_length_limits_is_refused(
    db_session: Session, app: FastAPI, text: str
) -> None:
    """The edited proof point must be a short sentence: 20 to 600 characters."""
    candidate = make_candidate(db_session)

    response = _admin(db_session, app).post(
        f"{CANDIDATES}/{candidate.id}/approve", json={"text": text}
    )

    assert response.status_code == 422
    assert _item_count(db_session) == 0


def test_review_is_one_time(db_session: Session, app: FastAPI) -> None:
    """An approved or rejected candidate cannot be decided again (409), and creates no 2nd item."""
    client = _admin(db_session, app)
    approved = make_candidate(db_session)
    rejected = make_candidate(db_session)

    assert client.post(f"{CANDIDATES}/{approved.id}/approve").status_code == 200
    assert client.post(f"{CANDIDATES}/{approved.id}/approve").status_code == 409
    assert client.post(f"{CANDIDATES}/{approved.id}/reject").status_code == 409
    assert client.post(f"{CANDIDATES}/{rejected.id}/reject").status_code == 200
    assert client.post(f"{CANDIDATES}/{rejected.id}/approve").status_code == 409
    assert _item_count(db_session) == 1


def test_a_hidden_candidate_must_be_rescued_before_approval(
    db_session: Session, app: FastAPI, embedding_queue: QueueRecorder
) -> None:
    """Approving a hidden candidate is 409; rescue lists it, and then it can be approved."""
    client = _admin(db_session, app)
    hidden = make_candidate(
        db_session,
        verdict=CandidateVerdict.AUTO_REJECTED,
        auto_reason=AutoRejectReason.TOO_VAGUE,
    )

    assert client.post(f"{CANDIDATES}/{hidden.id}/approve").status_code == 409
    rescued = client.post(f"{CANDIDATES}/{hidden.id}/rescue")

    assert rescued.status_code == 200
    assert rescued.json()["verdict"] == "pending" and rescued.json()["auto_reason"] is None
    assert [entry["id"] for entry in client.get(CANDIDATES).json()["items"]] == [str(hidden.id)]
    assert client.post(f"{CANDIDATES}/{hidden.id}/approve").status_code == 200
    assert len(embedding_queue.queued) == 1
    (row,) = _audit(db_session, "kb_candidate.rescued")
    assert row.summary is not None and row.summary["auto_reason"] == "too_vague"


def test_only_a_hidden_candidate_can_be_rescued(db_session: Session, app: FastAPI) -> None:
    """Rescuing a candidate that is already visible is 409."""
    candidate = make_candidate(db_session)

    assert _admin(db_session, app).post(f"{CANDIDATES}/{candidate.id}/rescue").status_code == 409


def test_unknown_candidates_are_404(db_session: Session, app: FastAPI) -> None:
    """A made-up id is 404 on read and on every action."""
    client = _admin(db_session, app)
    missing = uuid.uuid4()

    assert client.get(f"{CANDIDATES}/{missing}").status_code == 404
    for action in ("approve", "reject", "rescue"):
        assert client.post(f"{CANDIDATES}/{missing}/{action}").status_code == 404


# --- Reject -----------------------------------------------------------------------------


def test_reject_is_remembered_and_leaves_the_list(db_session: Session, app: FastAPI) -> None:
    """A rejected candidate leaves the review list, keeps its hash and creates no item."""
    candidate = make_candidate(db_session)
    client = _admin(db_session, app)

    response = client.post(f"{CANDIDATES}/{candidate.id}/reject")

    assert response.status_code == 200 and response.json()["review_state"] == "rejected"
    assert client.get(CANDIDATES).json()["total"] == 0
    db_session.refresh(candidate)
    assert candidate.reviewed_by is not None and candidate.reviewed_at is not None
    assert candidate.content_hash and _item_count(db_session) == 0


# --- Bulk -------------------------------------------------------------------------------


def test_bulk_approve_creates_items_and_skips_stale_rows(
    db_session: Session, app: FastAPI, embedding_queue: QueueRecorder
) -> None:
    """Bulk approve: waiting ones become items; missing, hidden and decided ones are skipped."""
    client = _admin(db_session, app)
    waiting = [make_candidate(db_session) for _ in range(3)]
    hidden = make_candidate(db_session, verdict=CandidateVerdict.AUTO_REJECTED)
    decided = make_candidate(db_session, review_state=CandidateReviewState.REJECTED)
    ids = [str(row.id) for row in (*waiting, hidden, decided)] + [str(uuid.uuid4())]

    response = client.post(f"{CANDIDATES}/bulk-approve", json={"ids": ids})

    assert response.status_code == 200
    body = response.json()
    assert body["succeeded"] == 3 and body["skipped"] == 3
    assert len(body["knowledge_item_ids"]) == 3
    items = db_session.scalars(select(KnowledgeItem)).all()
    assert len(items) == 3
    assert all(item.type is KnowledgeItemType.CASE_STUDY for item in items)
    assert all(item.status is KnowledgeItemStatus.APPROVED for item in items)
    assert sorted(embedding_queue.queued) == sorted(item.id for item in items)
    assert len(_audit(db_session, "kb_candidate.approved")) == 3
    for row in waiting:
        db_session.refresh(row)
        assert row.review_state is CandidateReviewState.APPROVED


def test_bulk_reject_marks_the_waiting_ones_and_skips_the_rest(
    db_session: Session, app: FastAPI
) -> None:
    """Bulk reject: waiting and hidden candidates are rejected; decided and missing ones skipped."""
    waiting = make_candidate(db_session)
    hidden = make_candidate(db_session, verdict=CandidateVerdict.AUTO_REJECTED)
    decided = make_candidate(db_session, review_state=CandidateReviewState.APPROVED)
    ids = [str(waiting.id), str(hidden.id), str(decided.id), str(uuid.uuid4())]

    body = _admin(db_session, app).post(f"{CANDIDATES}/bulk-reject", json={"ids": ids}).json()

    assert body == {"succeeded": 2, "skipped": 2, "knowledge_item_ids": []}
    for row in (waiting, hidden):
        db_session.refresh(row)
        assert row.review_state is CandidateReviewState.REJECTED
    db_session.refresh(decided)
    assert decided.review_state is CandidateReviewState.APPROVED


def test_bulk_ids_are_required_and_bounded(db_session: Session, app: FastAPI) -> None:
    """An empty list or more than 200 ids is refused."""
    client = _admin(db_session, app)

    assert client.post(f"{CANDIDATES}/bulk-approve", json={"ids": []}).status_code == 422
    too_many = {"ids": [str(uuid.uuid4()) for _ in range(201)]}
    assert client.post(f"{CANDIDATES}/bulk-reject", json=too_many).status_code == 422


# --- Audit ------------------------------------------------------------------------------


def test_audit_rows_hold_ids_and_flags_never_text(db_session: Session, app: FastAPI) -> None:
    """Approve and reject are audited with ids only: no candidate text anywhere in the rows."""
    client = _admin(db_session, app)
    approved = make_candidate(db_session, text=f"{SECRET_TEXT} cut costs by 40% last year.")
    rejected = make_candidate(db_session, text=f"{SECRET_TEXT} won an award in 2023 for work.")

    client.post(f"{CANDIDATES}/{approved.id}/approve")
    client.post(f"{CANDIDATES}/{rejected.id}/reject")

    (approve_row,) = _audit(db_session, "kb_candidate.approved")
    (reject_row,) = _audit(db_session, "kb_candidate.rejected")
    assert approve_row.object_type == "knowledge_candidate"
    assert approve_row.object_id == str(approved.id)
    assert approve_row.summary is not None
    assert set(approve_row.summary) == {"source_id", "knowledge_item_id", "edited"}
    assert reject_row.object_id == str(rejected.id)
    assert reject_row.summary == {"source_id": str(rejected.source_id), "verdict": "pending"}
    rows = (*_audit(db_session, "kb_item.created"), approve_row, reject_row)
    assert SECRET_TEXT not in "".join(str(row.summary) for row in rows)
    # The item lifecycle writes its usual two rows: created and approved.
    assert len(_audit(db_session, "kb_item.created")) == 1
    assert len(_audit(db_session, "kb_item.approved")) == 1

