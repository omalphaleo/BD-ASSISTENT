"""Tests for the /knowledge-items endpoints on a real PostgreSQL (M4-A1, D-088, D-113).

Needed because the knowledge base decides what text the AI may use: only an admin writes, every
role reads, approval queues the embedding job, editing an approved item sends it back to draft
(M4-A1 decision 1), a retired item is final, and every write is audited without item text. Users
are synthetic and sign in through a real session cookie; the queue is replaced by a recorder.
"""

import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.content import make_knowledge_embedding, make_knowledge_item
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import get_settings
from app.content.knowledge import DEFAULT_EMBEDDING_MODEL
from app.content.knowledge_api import get_embedding_queue
from app.content.models import (
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemStatus,
    KnowledgeItemType,
)
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

URL = "/knowledge-items"
# Wording that must never appear in an audit row.
SECRET_TEXT = "confidential-pricing-wording"

VALID_BODY = {
    "type": "solution",
    "title": "Salesforce migration",
    "body": "We move CRM data and automations to Salesforce.",
    "size_tags": ["smb"],
    "industry_tags": ["manufacturing"],
}


class QueueRecorder:
    """Stands in for the Procrastinate queue: remembers which items were queued."""

    def __init__(self, result: bool = True) -> None:
        self.queued: list[uuid.UUID] = []
        self.result = result

    def __call__(self, item_id: uuid.UUID) -> bool:
        self.queued.append(item_id)
        return self.result


@pytest.fixture
def queue() -> QueueRecorder:
    """A fresh queue recorder per test."""
    return QueueRecorder()


@pytest.fixture
def app(db_session: Session, queue: QueueRecorder) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session and the queue recorder."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_embedding_queue] = lambda: queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _admin_client(session: Session, app: FastAPI) -> TestClient:
    """A client signed in as a new admin."""
    return _client(session, app, make_user(session, role=UserRole.ADMIN))


def _audit_rows(session: Session, action: str) -> list[AuditLog]:
    """Every audit row of one action, oldest first."""
    return list(
        session.scalars(
            select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.occurred_at)
        )
    )


def _create(client: TestClient, **overrides: object) -> dict[str, object]:
    """Create a draft through the API and return its JSON."""
    response = client.post(URL, json={**VALID_BODY, **overrides})
    assert response.status_code == 201
    return response.json()


def test_anonymous_user_gets_401(db_session: Session, app: FastAPI) -> None:
    """Without a session a read answers 401; a write is stopped first by CSRF (403)."""
    client = _client(db_session, app, None)

    assert client.get(URL).status_code == 401
    assert client.post(URL, json=VALID_BODY).status_code == 403


@pytest.mark.parametrize("role", [UserRole.REP, UserRole.ADMIN])
def test_every_role_can_read(db_session: Session, app: FastAPI, role: UserRole) -> None:
    """D-113: reps and admins both list and open knowledge items."""
    item = make_knowledge_item(db_session)
    client = _client(db_session, app, make_user(db_session, role=role))

    listing = client.get(URL)
    detail = client.get(f"{URL}/{item.id}")

    assert listing.status_code == 200
    assert str(item.id) in [entry["id"] for entry in listing.json()["items"]]
    assert detail.status_code == 200


@pytest.mark.parametrize("role", [UserRole.REP])
def test_only_the_admin_can_write(db_session: Session, app: FastAPI, role: UserRole) -> None:
    """Reps get 403 on create, edit, approve and retire, and nothing changes."""
    item = make_knowledge_item(db_session)
    client = _client(db_session, app, make_user(db_session, role=role))

    responses = [
        client.post(URL, json=VALID_BODY),
        client.patch(f"{URL}/{item.id}", json={"title": "New title"}),
        client.post(f"{URL}/{item.id}/approve"),
        client.post(f"{URL}/{item.id}/retire"),
    ]

    assert [response.status_code for response in responses] == [403, 403, 403, 403]
    db_session.refresh(item)
    assert item.status is KnowledgeItemStatus.DRAFT
    assert len(list(db_session.scalars(select(KnowledgeItem)))) == 1


def test_create_saves_a_draft_with_hash_tags_and_author(
    db_session: Session, app: FastAPI, queue: QueueRecorder
) -> None:
    """A new item is a draft with the SHA-256 of its body, its tags, its author, and no job."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    client = _client(db_session, app, admin)

    body = _create(client, size_tags=["smb", "smb", "enterprise"])

    assert body["status"] == "draft"
    assert body["embedding_status"] is None
    assert body["size_tags"] == ["smb", "enterprise"]  # repeated tag dropped, order kept
    assert body["created_by"] == str(admin.id)
    row = db_session.get(KnowledgeItem, uuid.UUID(str(body["id"])))
    assert row is not None
    assert len(row.content_hash) == 64
    assert queue.queued == []


@pytest.mark.parametrize(
    "payload",
    [
        {**VALID_BODY, "title": "   "},  # blank title
        {**VALID_BODY, "body": ""},  # empty body
        {**VALID_BODY, "body": "x" * 8001},  # body over the limit
        {**VALID_BODY, "title": "t" * 256},  # title over the column length
        {**VALID_BODY, "size_tags": ["tiny"]},  # not a size profile key
        {**VALID_BODY, "industry_tags": ["fishing"]},  # not an industry profile key
        {**VALID_BODY, "type": "blog_post"},  # not an item type
        {**VALID_BODY, "status": "approved"},  # extra field: status is never set on create
    ],
)
def test_create_rejects_invalid_input(
    db_session: Session, app: FastAPI, payload: dict[str, object]
) -> None:
    """Blank, oversize, unknown-tag or extra fields answer 422 and save nothing."""
    client = _admin_client(db_session, app)

    assert client.post(URL, json=payload).status_code == 422
    assert db_session.scalars(select(KnowledgeItem)).first() is None


def test_create_audit_holds_the_type_but_never_the_text(db_session: Session, app: FastAPI) -> None:
    """The created audit row names the item and its type; the body wording is not in it."""
    client = _admin_client(db_session, app)

    body = _create(client, body=SECRET_TEXT, title=SECRET_TEXT)

    rows = _audit_rows(db_session, "kb_item.created")
    assert len(rows) == 1
    assert rows[0].object_id == body["id"]
    assert rows[0].summary == {"type": "solution"}
    assert SECRET_TEXT not in str(rows[0].summary)


def test_approve_makes_the_item_approved_and_queues_exactly_one_job(
    db_session: Session, app: FastAPI, queue: QueueRecorder
) -> None:
    """Approving a draft sets approver and time, reports 'pending', queues the job and audits."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    client = _client(db_session, app, admin)
    created = _create(client)

    response = client.post(f"{URL}/{created['id']}/approve")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "approved"
    assert body["approved_by"] == str(admin.id)
    assert body["approved_at"] is not None
    assert body["embedding_status"] == "pending"
    assert queue.queued == [uuid.UUID(str(created["id"]))]
    rows = _audit_rows(db_session, "kb_item.approved")
    assert [row.object_id for row in rows] == [created["id"]]


def test_approve_still_succeeds_when_a_job_is_already_waiting(
    db_session: Session, app: FastAPI, queue: QueueRecorder
) -> None:
    """If the queue says a job already waits (False), the approval is kept and answers 200."""
    queue.result = False
    client = _admin_client(db_session, app)
    created = _create(client)

    response = client.post(f"{URL}/{created['id']}/approve")

    assert response.status_code == 200
    assert response.json()["status"] == "approved"


@pytest.mark.parametrize("status", [KnowledgeItemStatus.APPROVED, KnowledgeItemStatus.RETIRED])
def test_approve_only_works_on_a_draft(
    db_session: Session, app: FastAPI, queue: QueueRecorder, status: KnowledgeItemStatus
) -> None:
    """Approving an approved or retired item answers 409, queues nothing and changes nothing."""
    item = make_knowledge_item(
        db_session,
        status=status,
        approved_at=now(),
        retired_at=now() if status.value == "retired" else None,
    )
    client = _admin_client(db_session, app)

    response = client.post(f"{URL}/{item.id}/approve")

    assert response.status_code == 409
    assert queue.queued == []
    db_session.refresh(item)
    assert item.status is status


def test_editing_an_approved_item_returns_it_to_draft_and_drops_its_vector(
    db_session: Session, app: FastAPI
) -> None:
    """Decision 1: a body edit sets the item to draft, clears approval, deletes the embedding."""
    item = make_knowledge_item(
        db_session,
        status=KnowledgeItemStatus.APPROVED,
        approved_at=now(),
        approved_by=make_user(db_session, role=UserRole.ADMIN).id,
    )
    make_knowledge_embedding(db_session, item=item)
    old_hash = item.content_hash
    client = _admin_client(db_session, app)

    response = client.patch(f"{URL}/{item.id}", json={"body": SECRET_TEXT})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "draft"
    assert body["approved_at"] is None
    assert body["approved_by"] is None
    assert body["embedding_status"] is None
    db_session.refresh(item)
    assert item.content_hash != old_hash
    assert db_session.scalars(select(KnowledgeEmbedding)).first() is None
    rows = _audit_rows(db_session, "kb_item.updated")
    assert len(rows) == 1
    assert rows[0].summary == {"changed_fields": ["body"], "returned_to_draft": True}
    assert SECRET_TEXT not in str(rows[0].summary)


def test_a_tag_only_edit_also_returns_an_approved_item_to_draft(
    db_session: Session, app: FastAPI
) -> None:
    """The rule is 'any edit to an approved item': changing only the tags also sends it back."""
    item = make_knowledge_item(db_session, status=KnowledgeItemStatus.APPROVED, approved_at=now())
    client = _admin_client(db_session, app)

    response = client.patch(f"{URL}/{item.id}", json={"industry_tags": ["healthcare"]})

    assert response.json()["status"] == "draft"
    assert response.json()["industry_tags"] == ["healthcare"]


def test_editing_a_draft_keeps_it_a_draft_and_recomputes_the_hash(
    db_session: Session, app: FastAPI
) -> None:
    """A draft edit changes the text and hash, stays a draft and is audited as not returned."""
    item = make_knowledge_item(db_session)
    old_hash = item.content_hash
    client = _admin_client(db_session, app)

    response = client.patch(f"{URL}/{item.id}", json={"title": "New", "body": "New body."})

    assert response.status_code == 200
    assert response.json()["status"] == "draft"
    db_session.refresh(item)
    assert item.content_hash != old_hash
    rows = _audit_rows(db_session, "kb_item.updated")
    assert rows[0].summary == {"changed_fields": ["body", "title"], "returned_to_draft": False}


def test_an_edit_that_changes_nothing_writes_no_audit_and_keeps_approval(
    db_session: Session, app: FastAPI
) -> None:
    """Sending the stored values again changes nothing: still approved, no audit row."""
    item = make_knowledge_item(db_session, status=KnowledgeItemStatus.APPROVED, approved_at=now())
    client = _admin_client(db_session, app)

    response = client.patch(f"{URL}/{item.id}", json={"title": item.title, "body": item.body})

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert _audit_rows(db_session, "kb_item.updated") == []


def test_update_rejects_an_empty_body_and_a_retired_item(db_session: Session, app: FastAPI) -> None:
    """An empty update is 422; editing a retired item is 409 (retired is final)."""
    retired = make_knowledge_item(db_session, status=KnowledgeItemStatus.RETIRED, retired_at=now())
    client = _admin_client(db_session, app)

    assert client.patch(f"{URL}/{retired.id}", json={}).status_code == 422
    assert client.patch(f"{URL}/{retired.id}", json={"title": "Again"}).status_code == 409


def test_retire_keeps_the_row_and_is_audited_and_final(db_session: Session, app: FastAPI) -> None:
    """Retiring an approved item sets retired_at, keeps approval history; a second retire is 409."""
    item = make_knowledge_item(db_session, status=KnowledgeItemStatus.APPROVED, approved_at=now())
    client = _admin_client(db_session, app)

    first = client.post(f"{URL}/{item.id}/retire")
    second = client.post(f"{URL}/{item.id}/retire")

    assert first.status_code == 200
    assert first.json()["status"] == "retired"
    assert first.json()["retired_at"] is not None
    assert first.json()["approved_at"] is not None  # kept as history
    assert first.json()["embedding_status"] is None
    assert second.status_code == 409
    rows = _audit_rows(db_session, "kb_item.retired")
    assert [row.summary for row in rows] == [{"from_status": "approved"}]


def test_a_draft_can_be_retired(db_session: Session, app: FastAPI) -> None:
    """Retiring a draft is how an unwanted draft is discarded."""
    item = make_knowledge_item(db_session)
    client = _admin_client(db_session, app)

    assert client.post(f"{URL}/{item.id}/retire").json()["status"] == "retired"


def test_unknown_id_answers_404_with_a_fixed_message(db_session: Session, app: FastAPI) -> None:
    """A missing item gives the same 404 body on read, edit, approve and retire."""
    client = _admin_client(db_session, app)
    missing = uuid.uuid4()

    responses = [
        client.get(f"{URL}/{missing}"),
        client.patch(f"{URL}/{missing}", json={"title": "x"}),
        client.post(f"{URL}/{missing}/approve"),
        client.post(f"{URL}/{missing}/retire"),
    ]

    assert [response.status_code for response in responses] == [404, 404, 404, 404]
    assert {response.json()["detail"] for response in responses} == {"Knowledge item not found"}


def test_list_filters_by_status_and_reports_a_total(db_session: Session, app: FastAPI) -> None:
    """The list can be limited to one status, and the total matches the returned items."""
    make_knowledge_item(db_session)
    approved = make_knowledge_item(
        db_session, status=KnowledgeItemStatus.APPROVED, approved_at=now()
    )
    client = _admin_client(db_session, app)

    everything = client.get(URL).json()
    only_approved = client.get(URL, params={"item_status": "approved"}).json()

    assert everything["total"] == 2
    assert only_approved["total"] == 1
    assert only_approved["items"][0]["id"] == str(approved.id)


@pytest.mark.parametrize(
    ("vector_hash", "model", "failed", "expected"),
    [
        ("same", DEFAULT_EMBEDDING_MODEL, False, "embedded"),
        ("other", DEFAULT_EMBEDDING_MODEL, False, "stale"),  # text changed since
        ("same", "some-older-model", False, "stale"),  # configured model changed since
        (None, None, False, "pending"),  # no vector yet
        (None, None, True, "failed"),  # job gave up
    ],
)
def test_embedding_status_is_derived_from_the_vector_and_the_failure_columns(
    db_session: Session,
    app: FastAPI,
    vector_hash: str | None,
    model: str | None,
    failed: bool,
    expected: str,
) -> None:
    """Embedded, stale (text or model changed), pending and failed are told apart."""
    item = make_knowledge_item(
        db_session,
        status=KnowledgeItemStatus.APPROVED,
        approved_at=now(),
        embedding_failed_at=now() if failed else None,
        embedding_error_class="AiUnavailableError" if failed else None,
    )
    if model is not None:
        make_knowledge_embedding(
            db_session,
            item=item,
            model_name=model,
            content_hash=item.content_hash if vector_hash == "same" else "b" * 64,
        )
    client = _admin_client(db_session, app)

    body = client.get(f"{URL}/{item.id}").json()

    assert body["embedding_status"] == expected
    assert body["embedding_error_class"] == ("AiUnavailableError" if failed else None)


def test_the_type_enum_is_exposed_unchanged(db_session: Session, app: FastAPI) -> None:
    """A case study can be created too (the type is stored as sent)."""
    client = _admin_client(db_session, app)

    body = _create(client, type=KnowledgeItemType.CASE_STUDY.value)

    assert body["type"] == "case_study"
