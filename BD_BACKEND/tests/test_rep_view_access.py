"""Tests for the read-only rep-to-rep view link (T-220).

Needed because one rep may now read another rep's campaigns, review queue and outbox, but the
rule "only the owner changes or sends anything" must still hold on the server. A fake engine
stands in for the drafting engine; all data is synthetic.
"""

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
from app.campaigns.review_api import get_regenerate_queue, get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import RepViewAccess, User, UserRole
from app.db import get_session
from app.main import app as real_app

GRANT_URL = "/users/view-access"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's session, a fake engine and a recording queue."""
    engine, queue = FakeDraftingEngine(), RecordingSequenceQueue()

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


def _link(session: Session, viewer: User, target: User) -> None:
    """Insert a view link directly (the grant API is tested separately)."""
    session.add(RepViewAccess(viewer_id=viewer.id, target_id=target.id))
    session.flush()


def test_viewer_sees_the_other_reps_campaign_and_queue(db_session: Session, app: FastAPI) -> None:
    """With a link, rep A lists and opens B's campaign and sees B's sequences in the queue."""
    viewer, target = make_user(db_session), make_user(db_session)
    campaign = make_campaign(db_session, owner=target)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)
    _link(db_session, viewer, target)
    client = _client(db_session, app, viewer)

    listed = client.get("/campaigns").json()
    detail = client.get(f"/campaigns/{campaign.id}")
    queue = client.get("/sequences").json()

    assert str(campaign.id) in {item["id"] for item in listed["items"]}
    assert detail.status_code == 200
    assert str(sequence.id) in {item["id"] for item in queue["items"]}


def test_without_a_link_the_other_rep_stays_invisible(db_session: Session, app: FastAPI) -> None:
    """No link: B's campaign is a 404 for A and absent from A's list."""
    viewer, target = make_user(db_session), make_user(db_session)
    campaign = make_campaign(db_session, owner=target)
    client = _client(db_session, app, viewer)

    assert client.get(f"/campaigns/{campaign.id}").status_code == 404
    assert str(campaign.id) not in {i["id"] for i in client.get("/campaigns").json()["items"]}


def test_the_link_is_one_way(db_session: Session, app: FastAPI) -> None:
    """A may view B, but B cannot view A."""
    viewer, target = make_user(db_session), make_user(db_session)
    campaign = make_campaign(db_session, owner=viewer)
    _link(db_session, viewer, target)

    answer = _client(db_session, app, target).get(f"/campaigns/{campaign.id}")

    assert answer.status_code == 404


def test_viewer_cannot_edit_approve_or_regenerate(db_session: Session, app: FastAPI) -> None:
    """Every write on B's campaign answers 403 for the viewer, even with the link."""
    viewer, target = make_user(db_session), make_user(db_session)
    campaign = make_campaign(db_session, owner=target)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)
    _link(db_session, viewer, target)
    client = _client(db_session, app, viewer)

    edit = client.patch(
        f"/sequences/{sequence.id}/emails/1", json={"ai_sections": {"opening": "Nope"}}
    )
    request_approval = client.post(f"/campaigns/sequences/{sequence.id}/request-approval")
    regenerate = client.post(f"/sequences/{sequence.id}/regenerate")

    assert (edit.status_code, request_approval.status_code, regenerate.status_code) == (
        403,
        403,
        403,
    )


def test_admin_grants_and_revokes_with_audit(db_session: Session, app: FastAPI) -> None:
    """The admin grant is stored and audited; revoking removes it and is audited too."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    viewer, target = make_user(db_session), make_user(db_session)
    client = _client(db_session, app, admin)
    body = {"viewer_id": str(viewer.id), "target_id": str(target.id)}

    granted = client.put(GRANT_URL, json=body)
    listed = client.get(GRANT_URL).json()
    revoked = client.request("DELETE", GRANT_URL, json=body)

    assert granted.status_code == 200
    assert len(listed) == 1
    assert revoked.status_code == 204
    assert db_session.get(RepViewAccess, (viewer.id, target.id)) is None
    actions = set(db_session.scalars(select(AuditLog.action)))
    assert {"user.view_access_granted", "user.view_access_revoked"} <= actions


def test_only_an_admin_manages_links(db_session: Session, app: FastAPI) -> None:
    """A rep cannot grant themselves access: 403 and no row."""
    rep, other = make_user(db_session), make_user(db_session)

    answer = _client(db_session, app, rep).put(
        GRANT_URL, json={"viewer_id": str(rep.id), "target_id": str(other.id)}
    )

    assert answer.status_code == 403
    assert db_session.get(RepViewAccess, (rep.id, other.id)) is None


def test_grant_rejects_self_and_non_reps(db_session: Session, app: FastAPI) -> None:
    """Self link is 409; a link to an admin (not a rep) is 404."""
    admin = make_user(db_session, role=UserRole.ADMIN)
    rep = make_user(db_session)
    client = _client(db_session, app, admin)

    same = client.put(GRANT_URL, json={"viewer_id": str(rep.id), "target_id": str(rep.id)})
    to_admin = client.put(GRANT_URL, json={"viewer_id": str(rep.id), "target_id": str(admin.id)})

    assert same.status_code == 409
    assert to_admin.status_code == 404
