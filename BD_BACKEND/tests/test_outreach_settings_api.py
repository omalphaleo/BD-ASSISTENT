"""Tests of the /sending endpoints on a real PostgreSQL (M5-A1).

Needed because the routes are the only way an admin changes limits, test recipients and
mailboxes: every route is admin only, answers use fixed messages that never echo the input,
a conflict is a 409 the screen can tell apart by `code`, and a signed-out caller gets 401.
Users are synthetic and sign in through a real session cookie.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.outreach import make_mailbox
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app

VALUES = {
    "mailbox_daily_cap": 30,
    "mailbox_hourly_cap": 8,
    "person_contact_limit": 3,
    "min_gap_business_days": 1,
    "company_daily_cap": 2,
    "cooling_off_days": 90,
    "window_start": "09:00",
    "window_end": "17:00",
    "sequence_day_gaps": "0,3,7",
}
SECRET_ADDRESS = "secret.person@example.com"


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """A client signed in as the user through a real session cookie (or anonymous)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _admin_client(db: Session, app: FastAPI) -> TestClient:
    """A client signed in as a new admin."""
    return _client(db, app, make_user(db, role=UserRole.ADMIN))


def _body(client: TestClient, **changes: object) -> dict[str, object]:
    """A full limits body built from the current versions, with the given value changes."""
    versions = client.get("/sending/limits").json()["versions"]
    return {"values": {**VALUES, **changes}, "versions": versions}


def test_get_limits_returns_defaults_and_zero_versions(db_session: Session, app: FastAPI) -> None:
    """With nothing saved, the admin sees the defaults at version 0."""
    response = _admin_client(db_session, app).get("/sending/limits")
    assert response.status_code == 200
    assert response.json()["values"] == VALUES
    assert set(response.json()["versions"].values()) == {0}


def test_put_limits_saves_and_returns_new_versions(db_session: Session, app: FastAPI) -> None:
    """A valid save returns the new value and bumps only that field's version."""
    client = _admin_client(db_session, app)
    response = client.put("/sending/limits", json=_body(client, mailbox_daily_cap=40))
    assert response.status_code == 200
    assert response.json()["values"]["mailbox_daily_cap"] == 40
    assert response.json()["versions"]["mailbox_daily_cap"] == 1
    assert response.json()["versions"]["company_daily_cap"] == 0


def test_conflict_is_409_with_code_and_confirming_saves(db_session: Session, app: FastAPI) -> None:
    """A daily limit the hourly cap cannot reach answers 409; the same body with confirm saves."""
    client = _admin_client(db_session, app)
    body = _body(client, mailbox_daily_cap=100)
    first = client.put("/sending/limits", json=body)
    assert first.status_code == 409
    assert first.json()["code"] == "limit_conflict"
    assert first.json()["warnings"] == ["hourly_cap_cannot_reach_daily_limit"]
    second = client.put("/sending/limits", json={**body, "confirm_conflicts": True})
    assert second.status_code == 200
    assert second.json()["values"]["mailbox_daily_cap"] == 100


def test_stale_versions_are_409_version_conflict(db_session: Session, app: FastAPI) -> None:
    """A save built from old versions answers 409 version_conflict and changes nothing."""
    client = _admin_client(db_session, app)
    stale = _body(client, mailbox_daily_cap=40)
    assert client.put("/sending/limits", json=stale).status_code == 200
    response = client.put(
        "/sending/limits", json={**stale, "values": {**VALUES, "mailbox_daily_cap": 45}}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "version_conflict"
    assert client.get("/sending/limits").json()["values"]["mailbox_daily_cap"] == 40


def test_invalid_values_are_422_without_echoing_input(db_session: Session, app: FastAPI) -> None:
    """An out-of-range value gives a 422 with fixed problem texts; a wrong type is rejected too."""
    client = _admin_client(db_session, app)
    response = client.put("/sending/limits", json=_body(client, mailbox_daily_cap=99999))
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_value"
    assert "99999" not in response.text
    wrong_type = client.put("/sending/limits", json=_body(client, mailbox_daily_cap="30"))
    assert wrong_type.status_code == 422


def test_test_recipients_round_trip(db_session: Session, app: FastAPI) -> None:
    """Whole-list PUT saves normalised addresses and bumps the version; GET returns them."""
    client = _admin_client(db_session, app)
    assert client.get("/sending/test-recipients").json() == {"addresses": [], "version": 0}
    response = client.put(
        "/sending/test-recipients", json={"addresses": [f" {SECRET_ADDRESS.upper()}"], "version": 0}
    )
    assert response.status_code == 200
    assert response.json() == {"addresses": [SECRET_ADDRESS], "version": 1}
    stale = client.put("/sending/test-recipients", json={"addresses": [], "version": 0})
    assert (stale.status_code, stale.json()["code"]) == (409, "version_conflict")
    bad = client.put("/sending/test-recipients", json={"addresses": ["nope"], "version": 1})
    assert bad.status_code == 422
    assert "nope" not in bad.text


def test_mailbox_create_list_update_flow(db_session: Session, app: FastAPI) -> None:
    """Create returns 201, the list shows it, PATCH renames it and deactivates it."""
    client = _admin_client(db_session, app)
    created = client.post(
        "/sending/mailboxes", json={"address": "Box@Example.com", "display_name": "Box"}
    )
    assert created.status_code == 201
    mailbox_id = created.json()["id"]
    assert created.json()["address"] == "box@example.com"
    assert [m["id"] for m in client.get("/sending/mailboxes").json()["items"]] == [mailbox_id]
    patched = client.patch(f"/sending/mailboxes/{mailbox_id}", json={"is_active": False})
    assert (patched.status_code, patched.json()["is_active"]) == (200, False)
    assert patched.json()["display_name"] == "Box"


def test_a_disconnected_mailbox_is_marked_and_cannot_be_activated(
    db_session: Session, app: FastAPI
) -> None:
    """The list marks only the disconnected row; activating it answers 409 with the fixed text."""
    client = _admin_client(db_session, app)
    manual = make_mailbox(db_session)
    gone = make_mailbox(db_session, address="gone@example.com")
    record(
        db_session,
        action=AuditAction.MAILBOX_DISCONNECTED,
        object_type="mailbox",
        object_id=str(gone.id),
    )

    listed = client.get("/sending/mailboxes").json()["items"]
    response = client.patch(f"/sending/mailboxes/{gone.id}", json={"is_active": True})

    assert {m["id"]: m["is_disconnected"] for m in listed} == {
        str(manual.id): False,
        str(gone.id): True,
    }
    assert response.status_code == 409
    assert response.json() == {
        "detail": "This mailbox is disconnected. The owner must connect it again.",
        "code": "mailbox_disconnected",
    }


def test_mailbox_errors_have_codes_and_fixed_messages(db_session: Session, app: FastAPI) -> None:
    """Duplicate address 409, unknown id 404, bad address and bad owner 422; none echo the input."""
    client = _admin_client(db_session, app)
    client.post("/sending/mailboxes", json={"address": "dup@example.com"})
    duplicate = client.post("/sending/mailboxes", json={"address": "dup@example.com"})
    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "address_taken")
    assert (
        client.patch("/sending/mailboxes/00000000-0000-0000-0000-000000000000", json={}).status_code
        == 404
    )
    bad = client.post("/sending/mailboxes", json={"address": "not-valid"})
    assert (bad.status_code, bad.json()["code"]) == (422, "invalid_address")
    owner = client.post(
        "/sending/mailboxes",
        json={"address": "o@example.com", "owner_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert (owner.status_code, owner.json()["code"]) == (422, "invalid_owner")
    assert "dup@example.com" not in duplicate.text


def test_address_cannot_be_changed_by_patch(db_session: Session, app: FastAPI) -> None:
    """PATCH ignores an address field: the identity of a mailbox in the history never changes."""
    client = _admin_client(db_session, app)
    mailbox = make_mailbox(db_session)
    response = client.patch(
        f"/sending/mailboxes/{mailbox.id}", json={"address": "other@example.com"}
    )
    assert response.status_code == 200
    assert response.json()["address"] == mailbox.address


REQUESTS = [
    ("get", "/sending/limits", None),
    ("put", "/sending/limits", {"values": VALUES, "versions": {}}),
    ("get", "/sending/test-recipients", None),
    ("put", "/sending/test-recipients", {"addresses": [], "version": 0}),
    ("get", "/sending/mailboxes", None),
    ("post", "/sending/mailboxes", {"address": "x@example.com"}),
    ("patch", "/sending/mailboxes/00000000-0000-0000-0000-000000000000", {}),
]


@pytest.mark.parametrize(("method", "url", "body"), REQUESTS)
@pytest.mark.parametrize("role", [UserRole.REP])
def test_rep_gets_403_everywhere(
    db_session: Session, app: FastAPI, role: UserRole, method: str, url: str, body: object
) -> None:
    """A rep is refused every /sending route except GET /limits."""
    if role is UserRole.REP and (method, url) == ("get", "/sending/limits"):
        pytest.skip("T-547: a rep may read the limits (see the read-only test below)")
    client = _client(db_session, app, make_user(db_session, role=role))
    assert (
        getattr(client, method)(url, **({"json": body} if body is not None else {})).status_code
        == 403
    )


def test_rep_reads_limits_but_cannot_save_them(db_session: Session, app: FastAPI) -> None:
    """T-547: a rep gets 200 on GET /sending/limits and 403 on PUT."""
    rep = _client(db_session, app, make_user(db_session, role=UserRole.REP))

    assert rep.get("/sending/limits").status_code == 200
    assert rep.put("/sending/limits", json={"values": VALUES, "versions": {}}).status_code == 403


@pytest.mark.parametrize(("method", "url", "body"), REQUESTS)
def test_signed_out_callers_are_refused(
    db_session: Session, app: FastAPI, method: str, url: str, body: object
) -> None:
    """Signed out: reads answer 401; writes answer 403 because the CSRF check runs first."""
    client = _client(db_session, app, None)
    response = getattr(client, method)(url, **({"json": body} if body is not None else {}))
    assert response.status_code == (401 if method == "get" else 403)
