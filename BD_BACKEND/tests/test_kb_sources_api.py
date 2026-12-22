"""Tests for the /knowledge-sources endpoints on a real PostgreSQL (T-607).

Needed because a source is where company knowledge enters: only an admin may add one, a bad file
(scanned PDF, wrong type, too big) is refused before anything is stored, the same content added
twice returns the existing source, retiring a source retires its undecided candidates (and its
approved items only when the admin chooses so), and audit rows hold ids and counts, never text.
Users are synthetic and sign in through a real session cookie; the job queues are recorders and
the file store is a temporary folder. No AI is called here.
"""

import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import procrastinate
import pytest
from csrf_client import CsrfTestClient
from factories.content import make_knowledge_item
from factories.core import make_user
from factories.knowledge_sources import make_candidate, make_source
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from knowledge_files import PROOF_PARAGRAPH, docx_bytes, markdown_bytes, scanned_pdf, text_pdf
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai import knowledge_tasks
from app.audit.models import AuditLog
from app.config import get_settings
from app.content import knowledge_sources, knowledge_sources_api
from app.content.knowledge_api import get_embedding_queue
from app.content.knowledge_sources_api import get_knowledge_storage, get_source_queue
from app.content.models import (
    CandidateReviewState,
    CandidateVerdict,
    KnowledgeCandidate,
    KnowledgeItemStatus,
    KnowledgeSource,
    KnowledgeSourceStatus,
)
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.imports.storage import LocalDiskStorage
from app.main import app as real_app
from app.worker import app as worker_app

SOURCES = "/knowledge-sources"
SECRET_TEXT = "confidential-pricing-wording"


class QueueRecorder:
    """Stands in for the Procrastinate queue: remembers which ids were queued."""

    def __init__(self) -> None:
        self.queued: list[uuid.UUID] = []

    def __call__(self, queued_id: uuid.UUID) -> bool:
        self.queued.append(queued_id)
        return True


@pytest.fixture
def source_queue() -> QueueRecorder:
    """Recorder for the pipeline job queue."""
    return QueueRecorder()


@pytest.fixture
def embedding_queue() -> QueueRecorder:
    """Recorder for the embedding job queue."""
    return QueueRecorder()


@pytest.fixture
def storage_dir(tmp_path: Path) -> Path:
    """The folder standing in for UPLOAD_DIR/knowledge."""
    return tmp_path / "knowledge"


@pytest.fixture
def app(
    db_session: Session,
    source_queue: QueueRecorder,
    embedding_queue: QueueRecorder,
    storage_dir: Path,
) -> Iterator[FastAPI]:
    """The real app wired to the rolled-back session, the two queue recorders and a temp store."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_source_queue] = lambda: source_queue
    real_app.dependency_overrides[get_embedding_queue] = lambda: embedding_queue
    real_app.dependency_overrides[get_knowledge_storage] = lambda: LocalDiskStorage(storage_dir)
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


def _upload(client: TestClient, content: bytes, name: str) -> Response:
    """POST a document as multipart form data."""
    return client.post(
        f"{SOURCES}/upload", files={"file": (name, content, "application/octet-stream")}
    )


def _stored_files(storage_dir: Path) -> list[Path]:
    """Files saved in the temp store (none if the folder was never created)."""
    return sorted(storage_dir.glob("*")) if storage_dir.exists() else []


def _source_count(session: Session) -> int:
    """How many source rows exist."""
    return session.scalar(select(func.count()).select_from(KnowledgeSource)) or 0


def _audit(session: Session, action: str) -> list[AuditLog]:
    """Every audit row of one action, oldest first."""
    return list(
        session.scalars(
            select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.occurred_at)
        )
    )


def _limit_settings(monkeypatch: pytest.MonkeyPatch, **limits: int) -> None:
    """Make the endpoints see smaller knowledge limits for one test."""
    real = get_settings()
    monkeypatch.setattr(
        knowledge_sources_api, "get_settings", lambda: real.model_copy(update=limits)
    )


# --- Permissions ------------------------------------------------------------------------


def test_anonymous_user_is_refused(db_session: Session, app: FastAPI) -> None:
    """Without a session a read answers 401 and a write is stopped first by CSRF (403)."""
    client = _client(db_session, app, None)

    assert client.get(SOURCES).status_code == 401
    assert client.post(f"{SOURCES}/text", json={"name": "x", "text": "y"}).status_code == 403


def test_a_rep_can_read_but_not_write(
    db_session: Session, app: FastAPI, source_queue: QueueRecorder, storage_dir: Path
) -> None:
    """D-113: every role reads sources; a rep gets 403 on every write and nothing is stored."""
    source = make_source(db_session)
    rep = _client(db_session, app, make_user(db_session, role=UserRole.REP))

    assert rep.get(SOURCES).status_code == 200
    assert rep.get(f"{SOURCES}/{source.id}").status_code == 200
    assert _upload(rep, b"Some text.", "notes.txt").status_code == 403
    assert rep.post(f"{SOURCES}/text", json={"name": "x", "text": "y"}).status_code == 403
    assert rep.post(f"{SOURCES}/{source.id}/retire", json={}).status_code == 403
    assert rep.post(f"{SOURCES}/{source.id}/retry").status_code == 403
    assert _source_count(db_session) == 1
    assert source_queue.queued == [] and _stored_files(storage_dir) == []


# --- Upload -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "build"),
    [
        ("report.pdf", lambda: text_pdf([PROOF_PARAGRAPH])),
        ("report.docx", docx_bytes),
        ("notes.txt", lambda: PROOF_PARAGRAPH.encode()),
        ("notes.md", lambda: markdown_bytes({"Results": PROOF_PARAGRAPH})),
    ],
)
def test_each_format_is_accepted_stored_and_queued(
    db_session: Session,
    app: FastAPI,
    source_queue: QueueRecorder,
    storage_dir: Path,
    name: str,
    build: Callable[[], bytes],
) -> None:
    """A valid document: 201, status uploaded, one stored file, one pipeline job queued."""
    content = build()  # built here, not at collection time
    response = _upload(_admin(db_session, app), content, name)

    assert response.status_code == 201
    body = response.json()
    assert body["already_existed"] is False
    assert body["source"]["status"] == "uploaded"
    assert body["source"]["source_type"] == "document"
    assert body["source"]["name"] == name
    assert source_queue.queued == [uuid.UUID(body["source"]["id"])]
    stored = _stored_files(storage_dir)
    assert len(stored) == 1 and stored[0].suffix == f".{name.rsplit('.', 1)[1]}"
    assert stored[0].read_bytes() == content


def test_scanned_pdf_is_refused_and_nothing_is_kept(
    db_session: Session, app: FastAPI, source_queue: QueueRecorder, storage_dir: Path
) -> None:
    """A scan with no text layer gets 422 "no text layer, OCR not supported"; no row, no file."""
    response = _upload(_admin(db_session, app), scanned_pdf(), "scan.pdf")

    assert response.status_code == 422
    assert response.json() == {
        "detail": "no text layer, OCR not supported",
        "code": "no_text_layer",
    }
    assert _source_count(db_session) == 0
    assert source_queue.queued == [] and _stored_files(storage_dir) == []


@pytest.mark.parametrize("name", ["deck.pptx", "photo.png", "sheet.xlsx", "noextension"])
def test_other_types_are_refused_with_415(
    db_session: Session, app: FastAPI, storage_dir: Path, name: str
) -> None:
    """Slides, images and spreadsheets are not accepted in this stage."""
    response = _upload(_admin(db_session, app), b"content", name)

    assert response.status_code == 415
    assert response.json()["code"] == "unsupported_type"
    assert _source_count(db_session) == 0 and _stored_files(storage_dir) == []


def test_a_damaged_file_is_refused_with_422(
    db_session: Session, app: FastAPI, storage_dir: Path
) -> None:
    """A file that is not what its name says gets 422 and is not stored."""
    response = _upload(_admin(db_session, app), b"definitely not a pdf", "broken.pdf")

    assert response.status_code == 422
    assert response.json()["code"] == "malformed"
    assert _source_count(db_session) == 0 and _stored_files(storage_dir) == []


def test_a_file_over_the_limit_is_413(
    db_session: Session, app: FastAPI, storage_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The size limit (KNOWLEDGE_UPLOAD_MAX_BYTES) is enforced: 413 and nothing stored."""
    _limit_settings(monkeypatch, knowledge_upload_max_bytes=100)

    response = _upload(_admin(db_session, app), b"A sentence of text. " * 5_000, "big.txt")

    assert response.status_code == 413
    assert response.json()["code"] == "too_large"
    assert _source_count(db_session) == 0 and _stored_files(storage_dir) == []


def test_the_default_limit_is_ten_megabytes() -> None:
    """The documented default: 10 MB per document."""
    assert get_settings().knowledge_upload_max_bytes == 10 * 1024 * 1024


def test_the_same_document_returns_the_existing_source(
    db_session: Session, app: FastAPI, source_queue: QueueRecorder, storage_dir: Path
) -> None:
    """Uploading identical bytes again: 200, the same source, no new row, file or job."""
    client = _admin(db_session, app)
    first = _upload(client, PROOF_PARAGRAPH.encode(), "a.txt")
    second = _upload(client, PROOF_PARAGRAPH.encode(), "renamed.txt")

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["already_existed"] is True
    assert second.json()["source"]["id"] == first.json()["source"]["id"]
    assert _source_count(db_session) == 1
    assert len(source_queue.queued) == 1 and len(_stored_files(storage_dir)) == 1


def test_a_retired_source_does_not_block_a_new_upload(
    db_session: Session, app: FastAPI, storage_dir: Path
) -> None:
    """After a source is retired the same file can be added again as a new source."""
    client = _admin(db_session, app)
    first = _upload(client, PROOF_PARAGRAPH.encode(), "a.txt").json()["source"]
    assert client.post(f"{SOURCES}/{first['id']}/retire", json={}).status_code == 200
    assert _stored_files(storage_dir) == []  # the retired file was deleted

    again = _upload(client, PROOF_PARAGRAPH.encode(), "a.txt")

    assert again.status_code == 201
    assert again.json()["source"]["id"] != first["id"]


def test_upload_does_not_apply_the_attachment_rules(db_session: Session, app: FastAPI) -> None:
    """Unlike campaign attachments: links in the text are fine and there is no five-file limit."""
    client = _admin(db_session, app)
    with_link = text_pdf(["See https://example.com for the 40% result. " * 4])

    assert _upload(client, with_link, "linked.pdf").status_code == 201
    for index in range(6):
        response = _upload(client, f"Document {index} says 40% growth.".encode(), f"{index}.txt")
        assert response.status_code == 201
    assert _source_count(db_session) == 7


# --- Pasted text ------------------------------------------------------------------------


def test_pasted_text_becomes_a_source_and_is_queued(
    db_session: Session, app: FastAPI, source_queue: QueueRecorder
) -> None:
    """Pasted text: 201, type text, the text kept on the row, one job queued."""
    response = _admin(db_session, app).post(
        f"{SOURCES}/text", json={"name": "About page", "text": PROOF_PARAGRAPH}
    )

    assert response.status_code == 201
    body = response.json()["source"]
    assert body["source_type"] == "text" and body["name"] == "About page"
    assert body["size_bytes"] == len(PROOF_PARAGRAPH.encode())
    assert source_queue.queued == [uuid.UUID(body["id"])]
    stored = db_session.get(KnowledgeSource, uuid.UUID(body["id"]))
    assert stored is not None and stored.text_body == PROOF_PARAGRAPH


def test_the_same_pasted_text_returns_the_existing_source(
    db_session: Session, app: FastAPI
) -> None:
    """The same text again (even with Windows line endings) is a duplicate: 200, same id."""
    client = _admin(db_session, app)
    first = client.post(f"{SOURCES}/text", json={"name": "A", "text": "Line one.\nLine two."})
    second = client.post(f"{SOURCES}/text", json={"name": "B", "text": "Line one.\r\nLine two."})

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["source"]["id"] == first.json()["source"]["id"]


def test_blank_pasted_text_is_refused(db_session: Session, app: FastAPI) -> None:
    """Text that is only whitespace has nothing to read: 422."""
    response = _admin(db_session, app).post(f"{SOURCES}/text", json={"name": "x", "text": " \n "})

    assert response.status_code == 422
    assert _source_count(db_session) == 0


def test_pasted_text_over_the_limit_is_413(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Text longer than KNOWLEDGE_TEXT_MAX_CHARS is refused with 413."""
    _limit_settings(monkeypatch, knowledge_text_max_chars=50)

    response = _admin(db_session, app).post(
        f"{SOURCES}/text", json={"name": "x", "text": "word " * 100}
    )

    assert response.status_code == 413
    assert _source_count(db_session) == 0


# --- Read, retry, retire ----------------------------------------------------------------


def test_list_and_get_show_status_note_and_candidate_counts(
    db_session: Session, app: FastAPI
) -> None:
    """A source shows its candidate counts: waiting, hidden, approved and rejected."""
    source = make_source(db_session, note="Reached the limit of 60 AI calls.")
    make_candidate(db_session, source=source)
    make_candidate(db_session, source=source, verdict=CandidateVerdict.AUTO_REJECTED)
    make_candidate(db_session, source=source, review_state=CandidateReviewState.APPROVED)
    make_candidate(db_session, source=source, review_state=CandidateReviewState.REJECTED)
    client = _admin(db_session, app)

    one = client.get(f"{SOURCES}/{source.id}").json()
    listing = client.get(SOURCES).json()

    assert one["counts"] == {"pending_review": 1, "auto_rejected": 1, "approved": 1, "rejected": 1}
    assert one["note"] == "Reached the limit of 60 AI calls."
    assert listing["total"] == 1 and listing["items"][0]["id"] == str(source.id)
    assert client.get(f"{SOURCES}/{uuid.uuid4()}").status_code == 404


def test_a_failed_source_can_be_retried(
    db_session: Session, app: FastAPI, source_queue: QueueRecorder
) -> None:
    """Retry clears the error, sets the source back to uploaded and queues the job again."""
    source = make_source(
        db_session, status=KnowledgeSourceStatus.FAILED, error_message="The AI service was down."
    )
    client = _admin(db_session, app)

    response = client.post(f"{SOURCES}/{source.id}/retry")

    assert response.status_code == 200
    assert response.json()["status"] == "uploaded" and response.json()["error_message"] is None
    assert source_queue.queued == [source.id]
    # A source that did not fail cannot be retried.
    assert client.post(f"{SOURCES}/{source.id}/retry").status_code == 409


def test_retire_retires_undecided_candidates_and_keeps_approved_items(
    db_session: Session, app: FastAPI, storage_dir: Path
) -> None:
    """Default retire: waiting and hidden candidates become retired; approved items stay in use."""
    client = _admin(db_session, app)
    source = client.post(f"{SOURCES}/text", json={"name": "T", "text": "Text."}).json()["source"]
    source_row = db_session.get(KnowledgeSource, uuid.UUID(source["id"]))
    assert source_row is not None
    item = make_knowledge_item(db_session, status=KnowledgeItemStatus.APPROVED, approved_at=now())
    waiting = make_candidate(db_session, source=source_row)
    hidden = make_candidate(db_session, source=source_row, verdict=CandidateVerdict.AUTO_REJECTED)
    rejected = make_candidate(
        db_session, source=source_row, review_state=CandidateReviewState.REJECTED
    )
    approved = make_candidate(
        db_session,
        source=source_row,
        review_state=CandidateReviewState.APPROVED,
        knowledge_item_id=item.id,
    )

    response = client.post(
        f"{SOURCES}/{source['id']}/retire", json={"retire_approved_items": False}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["candidates_retired"] == 2 and body["items_retired"] == 0
    assert body["source"]["retired_at"] is not None
    db_session.expire_all()
    states = {
        name: db_session.get(KnowledgeCandidate, row.id).review_state  # type: ignore[union-attr]
        for name, row in (
            ("waiting", waiting),
            ("hidden", hidden),
            ("rejected", rejected),
            ("approved", approved),
        )
    }
    # Decisions already taken are kept: a rejection stays remembered, an approval stays approved.
    assert states == {
        "waiting": CandidateReviewState.RETIRED,
        "hidden": CandidateReviewState.RETIRED,
        "rejected": CandidateReviewState.REJECTED,
        "approved": CandidateReviewState.APPROVED,
    }
    assert item.status is KnowledgeItemStatus.APPROVED


def test_retire_with_the_choice_also_retires_approved_items(
    db_session: Session, app: FastAPI
) -> None:
    """retire_approved_items=true retires the items approved from the source, and audits them."""
    client = _admin(db_session, app)
    source = make_source(db_session)
    item = make_knowledge_item(db_session, status=KnowledgeItemStatus.APPROVED, approved_at=now())
    make_candidate(
        db_session,
        source=source,
        review_state=CandidateReviewState.APPROVED,
        knowledge_item_id=item.id,
    )

    response = client.post(f"{SOURCES}/{source.id}/retire", json={"retire_approved_items": True})

    assert response.status_code == 200 and response.json()["items_retired"] == 1
    db_session.refresh(item)
    assert item.status is KnowledgeItemStatus.RETIRED and item.retired_at is not None
    assert [row.object_id for row in _audit(db_session, "kb_item.retired")] == [str(item.id)]
    # Retiring twice is refused.
    assert client.post(f"{SOURCES}/{source.id}/retire", json={}).status_code == 409


def test_a_retired_source_leaves_the_default_list(db_session: Session, app: FastAPI) -> None:
    """Retired sources are hidden from the list unless asked for."""
    client = _admin(db_session, app)
    source = make_source(db_session)
    client.post(f"{SOURCES}/{source.id}/retire", json={})

    assert client.get(SOURCES).json()["total"] == 0
    assert client.get(SOURCES, params={"include_retired": "true"}).json()["total"] == 1


# --- Audit ------------------------------------------------------------------------------


def test_audit_rows_hold_ids_and_counts_never_text(db_session: Session, app: FastAPI) -> None:
    """source created and retired are audited with ids and counts only (no names, no text)."""
    client = _admin(db_session, app)
    created = client.post(
        f"{SOURCES}/text", json={"name": SECRET_TEXT, "text": f"{SECRET_TEXT} 40% growth."}
    ).json()["source"]
    client.post(f"{SOURCES}/{created['id']}/retire", json={})

    (created_row,) = _audit(db_session, "kb_source.created")
    (retired_row,) = _audit(db_session, "kb_source.retired")

    assert created_row.object_id == created["id"] and retired_row.object_id == created["id"]
    assert created_row.summary == {"source_type": "text", "size_bytes": created["size_bytes"]}
    assert retired_row.summary == {
        "candidates_retired": 0,
        "items_retired": 0,
        "retire_approved_items": False,
    }
    assert SECRET_TEXT not in str(created_row.summary) + str(retired_row.summary)


# --- Names that must agree --------------------------------------------------------------


def test_task_name_agrees_and_the_task_is_registered_with_three_attempts() -> None:
    """content and ai hold the same task name, and the worker knows it with three attempts."""
    assert knowledge_sources.PROCESS_SOURCE_TASK_NAME == knowledge_tasks.PROCESS_SOURCE_TASK_NAME
    task = worker_app.tasks[knowledge_tasks.PROCESS_SOURCE_TASK_NAME]

    assert task.retry_strategy is not None
    assert task.retry_strategy.max_attempts == knowledge_tasks.SOURCE_MAX_ATTEMPTS == 3
    assert "app.ai.knowledge_tasks" in worker_app.import_paths


def test_queue_source_defers_by_name_once_per_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """The job is queued by name with only the source id; a second queue for it is refused."""
    connector = InMemoryConnector()
    monkeypatch.setattr(knowledge_sources, "worker_app", procrastinate.App(connector=connector))
    source_id = uuid.uuid4()

    first = knowledge_sources.queue_source_processing(source_id)
    second = knowledge_sources.queue_source_processing(source_id)

    assert (first, second) == (True, False)
    (job,) = connector.jobs.values()
    assert job["task_name"] == "ai.process_knowledge_source"
    assert job["args"] == {"source_id": str(source_id)}
    assert job["queueing_lock"] == knowledge_sources.source_queueing_lock(source_id)
