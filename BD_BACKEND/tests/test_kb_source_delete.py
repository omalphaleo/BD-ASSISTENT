"""Tests for permanently deleting a knowledge source, on a real PostgreSQL (T-616).

Needed because deleting is final and touches many tables: the source, its chunks, candidates and
pages must all go in one transaction, other sources must stay untouched, a source that is still
being processed must be refused, approved items must stay in use unless the admin asks for them to
be deleted, an item that a campaign draft cites must be retired instead of deleted, the uploaded
file must be removed after the commit (and a failing file delete must not undo the database
delete), and the audit row must hold ids and counts only. Users are synthetic and sign in through
a real session cookie; the file store is a temporary folder or a failing fake.
"""

import io
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import make_email_sequence
from factories.content import make_knowledge_embedding, make_knowledge_item
from factories.core import make_user
from factories.knowledge_sources import make_candidate, make_chunk, make_page, make_source
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.content.knowledge_sources_api import get_knowledge_storage
from app.content.models import (
    CandidateReviewState,
    CandidateVerdict,
    KnowledgeCandidate,
    KnowledgeChunk,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
    KnowledgeSource,
    KnowledgeSourcePage,
    KnowledgeSourceStatus,
    KnowledgeSourceType,
)
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.imports.errors import StorageError
from app.imports.storage import LocalDiskStorage, new_storage_key
from app.main import app as real_app

SOURCES = "/knowledge-sources"
SECRET_NAME = "confidential-client-list.pdf"


class FailingStorage:
    """A file store whose delete always fails, standing in for a disk error."""

    def save(self, key: str, source: BinaryIO) -> int:
        """Not used here."""
        raise NotImplementedError

    def open(self, key: str) -> BinaryIO:
        """Not used here."""
        raise NotImplementedError

    def delete(self, key: str) -> None:
        """Always fail, like a filesystem error."""
        raise StorageError("could not delete the file")


@pytest.fixture
def storage_dir(tmp_path: Path) -> Path:
    """The folder standing in for UPLOAD_DIR/knowledge."""
    return tmp_path / "knowledge"


@pytest.fixture
def app(db_session: Session, storage_dir: Path) -> Iterator[FastAPI]:
    """The real app wired to the rolled-back session and a temporary file store."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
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


def _count(db: Session, model: type) -> int:
    """How many rows a table has."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def _approved_item(db: Session) -> KnowledgeItem:
    """An approved knowledge item with its embedding row."""
    item = make_knowledge_item(db, status=KnowledgeItemStatus.APPROVED, approved_at=now())
    make_knowledge_embedding(db, item=item)
    return item


def _source_with_children(db: Session, **overrides: object) -> KnowledgeSource:
    """A ready source with a chunk, a waiting, a hidden and a rejected candidate."""
    source = make_source(db, **overrides)
    chunk = make_chunk(db, source)
    make_candidate(db, source=source, chunk=chunk)
    make_candidate(db, source=source, chunk=chunk, verdict=CandidateVerdict.AUTO_REJECTED)
    make_candidate(db, source=source, chunk=chunk, review_state=CandidateReviewState.REJECTED)
    return source


def _approve_from(db: Session, source: KnowledgeSource, item: KnowledgeItem) -> KnowledgeCandidate:
    """An approved candidate of the source that points at the item."""
    return make_candidate(
        db,
        source=source,
        review_state=CandidateReviewState.APPROVED,
        knowledge_item_id=item.id,
    )


def _audit(db: Session, action: str) -> list[AuditLog]:
    """Every audit row of one action."""
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_deleting_a_text_source_removes_it_and_all_its_children_only(
    db_session: Session, app: FastAPI
) -> None:
    """Chunks and candidates of the source go; another source and its rows are untouched."""
    source = _source_with_children(db_session)
    other = _source_with_children(db_session)

    response = _admin(db_session, app).delete(f"{SOURCES}/{source.id}")

    assert response.status_code == 200
    assert response.json() == {
        "chunks_deleted": 1,
        "candidates_deleted": 3,
        "pages_deleted": 0,
        "items_deleted": 0,
        "items_retired": 0,
    }
    db_session.expire_all()
    assert db_session.get(KnowledgeSource, source.id) is None
    for model in (KnowledgeChunk, KnowledgeCandidate):
        assert db_session.scalar(
            select(func.count()).select_from(model).where(model.source_id == source.id)
        ) == 0
    assert db_session.get(KnowledgeSource, other.id) is not None
    assert _count(db_session, KnowledgeChunk) == 1 and _count(db_session, KnowledgeCandidate) == 3


def test_deleting_a_document_removes_the_stored_file(
    db_session: Session, app: FastAPI, storage_dir: Path
) -> None:
    """The uploaded file is deleted from the store after the commit."""
    storage = LocalDiskStorage(storage_dir)
    key = new_storage_key("pdf")
    storage.save(key, io.BytesIO(b"%PDF synthetic"))
    source = _source_with_children(
        db_session,
        source_type=KnowledgeSourceType.DOCUMENT,
        storage_key=key,
        text_body=None,
        name=SECRET_NAME,
    )
    assert (storage_dir / key).exists()

    response = _admin(db_session, app).delete(f"{SOURCES}/{source.id}")

    assert response.status_code == 200
    assert not (storage_dir / key).exists()
    assert db_session.get(KnowledgeSource, source.id) is None


def test_a_failed_file_delete_does_not_undo_the_database_delete(
    db_session: Session, app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """A storage error is logged without the file name, and the source is still gone."""
    real_app.dependency_overrides[get_knowledge_storage] = lambda: FailingStorage()
    key = new_storage_key("pdf")
    source = _source_with_children(
        db_session,
        source_type=KnowledgeSourceType.DOCUMENT,
        storage_key=key,
        text_body=None,
        name=SECRET_NAME,
    )

    with caplog.at_level("WARNING"):
        response = _admin(db_session, app).delete(f"{SOURCES}/{source.id}")

    assert response.status_code == 200
    db_session.expire_all()
    assert db_session.get(KnowledgeSource, source.id) is None
    assert "could not delete a knowledge file" in caplog.text
    assert key not in caplog.text and SECRET_NAME not in caplog.text


def test_deleting_a_website_removes_its_pages_and_chunks(
    db_session: Session, app: FastAPI
) -> None:
    """Page rows go with a website source and are counted in the answer."""
    source = _source_with_children(
        db_session, source_type=KnowledgeSourceType.WEBSITE, start_url="https://alphaleo.tech/"
    )
    page = make_page(db_session, source)
    make_page(db_session, source)
    chunk = db_session.scalars(
        select(KnowledgeChunk).where(KnowledgeChunk.source_id == source.id)
    ).one()
    chunk.page_id = page.id
    other = make_source(
        db_session, source_type=KnowledgeSourceType.WEBSITE, start_url="https://x.test/"
    )
    make_page(db_session, other)

    response = _admin(db_session, app).delete(f"{SOURCES}/{source.id}")

    assert response.status_code == 200 and response.json()["pages_deleted"] == 2
    db_session.expire_all()
    assert _count(db_session, KnowledgeSourcePage) == 1  # only the other source's page
    assert db_session.get(KnowledgeSource, other.id) is not None


@pytest.mark.parametrize(
    "status",
    [
        KnowledgeSourceStatus.UPLOADED,
        KnowledgeSourceStatus.EXTRACTING,
        KnowledgeSourceStatus.CHUNKED,
    ],
)
def test_a_source_in_progress_cannot_be_deleted(
    db_session: Session, app: FastAPI, status: KnowledgeSourceStatus
) -> None:
    """Uploaded, extracting and chunked sources answer 409 with a readable message; nothing goes."""
    source = _source_with_children(db_session, status=status)

    response = _admin(db_session, app).delete(f"{SOURCES}/{source.id}")

    assert response.status_code == 409
    assert "still being processed" in response.json()["detail"]
    db_session.expire_all()
    assert db_session.get(KnowledgeSource, source.id) is not None
    assert _count(db_session, KnowledgeCandidate) == 3
    assert _audit(db_session, "kb_source.deleted") == []


@pytest.mark.parametrize("status", [KnowledgeSourceStatus.READY, KnowledgeSourceStatus.FAILED])
def test_finished_failed_and_retired_sources_can_be_deleted(
    db_session: Session, app: FastAPI, status: KnowledgeSourceStatus
) -> None:
    """A ready or failed source, and a retired one, can be deleted."""
    source = make_source(db_session, status=status)
    retired = make_source(db_session, retired_at=now())
    client = _admin(db_session, app)

    assert client.delete(f"{SOURCES}/{source.id}").status_code == 200
    assert client.delete(f"{SOURCES}/{retired.id}").status_code == 200


def test_an_unknown_source_is_404(db_session: Session, app: FastAPI) -> None:
    """An unknown ID gives 404."""
    assert _admin(db_session, app).delete(f"{SOURCES}/{uuid.uuid4()}").status_code == 404


def test_a_rep_and_an_anonymous_user_cannot_delete(db_session: Session, app: FastAPI) -> None:
    """A rep gets 403 and an anonymous write stops at CSRF (403); nothing is deleted."""
    source = _source_with_children(db_session)
    rep = _client(db_session, app, make_user(db_session, role=UserRole.REP))
    anonymous = _client(db_session, app, None)

    assert rep.delete(f"{SOURCES}/{source.id}").status_code == 403
    assert anonymous.delete(f"{SOURCES}/{source.id}").status_code == 403
    db_session.expire_all()
    assert db_session.get(KnowledgeSource, source.id) is not None
    assert _audit(db_session, "kb_source.deleted") == []


def test_by_default_approved_items_stay_approved_and_in_use(
    db_session: Session, app: FastAPI
) -> None:
    """delete_approved_items=false: the item and its embedding stay; only the candidate goes."""
    source = make_source(db_session)
    item = _approved_item(db_session)
    _approve_from(db_session, source, item)

    response = _admin(db_session, app).delete(f"{SOURCES}/{source.id}")

    assert response.status_code == 200
    assert response.json()["items_deleted"] == 0 and response.json()["items_retired"] == 0
    db_session.expire_all()
    kept = db_session.get(KnowledgeItem, item.id)
    assert kept is not None and kept.status is KnowledgeItemStatus.APPROVED
    assert _count(db_session, KnowledgeEmbedding) == 1
    assert _count(db_session, KnowledgeCandidate) == 0


def test_with_the_choice_unused_approved_items_and_embeddings_are_deleted(
    db_session: Session, app: FastAPI
) -> None:
    """delete_approved_items=true deletes an unused item and its embedding row."""
    source = make_source(db_session)
    item = _approved_item(db_session)
    _approve_from(db_session, source, item)

    response = _admin(db_session, app).delete(
        f"{SOURCES}/{source.id}", params={"delete_approved_items": "true"}
    )

    assert response.status_code == 200
    assert response.json()["items_deleted"] == 1 and response.json()["items_retired"] == 0
    db_session.expire_all()
    assert db_session.get(KnowledgeItem, item.id) is None
    assert _count(db_session, KnowledgeEmbedding) == 0


def test_an_item_cited_by_a_campaign_sequence_is_retired_not_deleted(
    db_session: Session, app: FastAPI
) -> None:
    """A used item is retired (so its drafts stay checkable); an unused one is deleted."""
    source = make_source(db_session)
    used = _approved_item(db_session)
    unused = _approved_item(db_session)
    _approve_from(db_session, source, used)
    _approve_from(db_session, source, unused)
    make_email_sequence(db_session, knowledge_item_ids=[str(uuid.uuid4()), str(used.id)])
    make_email_sequence(db_session, knowledge_item_ids=None)  # a sequence with no record
    make_email_sequence(db_session, knowledge_item_ids={"not": "a list"})  # an odd value

    response = _admin(db_session, app).delete(
        f"{SOURCES}/{source.id}", params={"delete_approved_items": "true"}
    )

    assert response.status_code == 200
    assert response.json()["items_deleted"] == 1 and response.json()["items_retired"] == 1
    db_session.expire_all()
    kept = db_session.get(KnowledgeItem, used.id)
    assert kept is not None
    assert kept.status is KnowledgeItemStatus.RETIRED and kept.retired_at is not None
    assert db_session.get(KnowledgeItem, unused.id) is None
    assert [row.object_id for row in _audit(db_session, "kb_item.retired")] == [str(used.id)]


def test_items_of_other_sources_are_never_deleted(db_session: Session, app: FastAPI) -> None:
    """Only the items approved from the deleted source are touched."""
    source = make_source(db_session)
    other = make_source(db_session)
    mine = _approved_item(db_session)
    theirs = _approved_item(db_session)
    _approve_from(db_session, source, mine)
    _approve_from(db_session, other, theirs)

    _admin(db_session, app).delete(
        f"{SOURCES}/{source.id}", params={"delete_approved_items": "true"}
    )

    db_session.expire_all()
    assert db_session.get(KnowledgeItem, mine.id) is None
    assert db_session.get(KnowledgeItem, theirs.id) is not None
    assert _count(db_session, KnowledgeCandidate) == 1


def test_the_audit_row_holds_ids_and_counts_only_and_outlives_the_source(
    db_session: Session, app: FastAPI
) -> None:
    """kb_source.deleted has the source id and counts; no name, text or file name."""
    source = _source_with_children(db_session, name=SECRET_NAME, text_body="confidential wording")
    item = _approved_item(db_session)
    _approve_from(db_session, source, item)

    _admin(db_session, app).delete(
        f"{SOURCES}/{source.id}", params={"delete_approved_items": "true"}
    )

    (row,) = _audit(db_session, "kb_source.deleted")
    assert row.object_id == str(source.id)
    assert row.summary == {
        "source_type": "text",
        # Two chunks: _source_with_children makes one, and _approve_from makes a candidate without
        # a chunk, so the candidate factory adds a second one. Four candidates: three plus that one.
        "chunks_deleted": 2,
        "candidates_deleted": 4,
        "pages_deleted": 0,
        "delete_approved_items": True,
        "items_deleted": 1,
        "items_retired": 0,
    }
    assert SECRET_NAME not in str(row.summary) and "confidential" not in str(row.summary)
    assert db_session.get(KnowledgeSource, source.id) is None  # the audit row remains regardless
