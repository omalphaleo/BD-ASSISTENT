"""Tests for /search endpoints, including the Rep-owned leads boundary (M3-A2).

Needed because the route layer enforces who may search (VIEW_ALL_LEADS, every signed-in BD
user, D-001), turns an invalid FilterSet into 422 without echoing lead data, and returns the
page shape the generated client relies on. The assigned view must derive ownership from the
session and use contact history for Done/Pending. Users are synthetic and sign in through a real
session cookie.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.leads import make_company, make_person, make_touch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import LeadStatusFlagType
from app.leads.search import MAX_FILTER_OPTIONS
from app.main import app as real_app

SEARCH_URL = "/search/leads"
OPTIONS_URL = "/search/filter-options"
ASSIGNED_URL = "/search/assigned"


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


def test_anonymous_user_gets_401(db_session: Session, app: FastAPI) -> None:
    """Without a session the GET route answers 401; the POST route is stopped by CSRF (403)."""
    client = _client(db_session, app, None)

    # POST needs a CSRF token that only a session carries, so the CSRF guard answers first.
    assert client.post(SEARCH_URL, json={}).status_code == 403
    assert client.get(OPTIONS_URL).status_code == 401


@pytest.mark.parametrize("role", list(UserRole))
def test_every_signed_in_role_can_search(db_session: Session, app: FastAPI, role: UserRole) -> None:
    """Reps, managers and admins all see every lead (D-001, D-026): 200 for each role."""
    user = make_user(db_session, role=role)
    person = make_person(db_session, first_name="Visible")
    client = _client(db_session, app, user)

    response = client.post(SEARCH_URL, json={})

    assert response.status_code == 200
    assert str(person.id) in {row["person_id"] for row in response.json()["items"]}


def test_search_returns_the_page_shape(db_session: Session, app: FastAPI) -> None:
    """The response has items, total, limit and offset, and the row carries the agreed fields."""
    company = make_company(db_session, industry="Banking")
    person = make_person(db_session, company_id=company.id, title="CFO")
    client = _client(db_session, app, make_user(db_session))

    body = client.post(
        SEARCH_URL, json={"filters": {"industries": ["banking"]}, "limit": 10, "offset": 0}
    ).json()

    assert (body["total"], body["limit"], body["offset"]) == (1, 10, 0)
    [row] = body["items"]
    assert row["person_id"] == str(person.id) and row["title"] == "CFO"
    assert row["company"]["industry"] == "Banking"
    assert set(row) >= {"primary_email", "owner", "flags", "badges", "last_contacted_at"}


def test_unknown_filter_field_is_422(db_session: Session, app: FastAPI) -> None:
    """A field FilterSet does not declare is rejected with 422, not ignored."""
    client = _client(db_session, app, make_user(db_session))

    response = client.post(SEARCH_URL, json={"filters": {"salary": 5}})

    assert response.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"filters": {"eligible_only": True, "show_opted_out": True}},
        {"filters": {"revenue_min": 10, "revenue_max": 1}},
        {"filters": {"flags_include": ["partner"], "flags_exclude": ["partner"]}},
        {"sort": "salary"},
        {"limit": 0},
        {"limit": 1000},
        {"offset": -5},
        {"unknown_top_level": 1},
    ],
)
def test_invalid_requests_are_422(db_session: Session, app: FastAPI, body: dict) -> None:
    """Contradictory filters, an unsupported sort, bad paging or an extra field: 422."""
    client = _client(db_session, app, make_user(db_session))

    assert client.post(SEARCH_URL, json=body).status_code == 422


def test_filter_options_lists_real_values_and_fixed_lists(
    db_session: Session, app: FastAPI
) -> None:
    """Options come from the data (case-deduplicated) plus the fixed size bands and flags."""
    make_company(
        db_session,
        industry="OptionsTest Industry",
        hq_country="Zedland",
        technologies=["optionstest-tech"],
        latest_funding_round_type="OptionsTest Round",
    )
    make_company(db_session, industry="optionstest industry")
    make_person(db_session, country="zedland", state="Zed State")
    client = _client(db_session, app, make_user(db_session))

    body = client.get(OPTIONS_URL).json()

    assert sum(v.lower() == "optionstest industry" for v in body["industries"]) == 1
    assert sum(v.lower() == "zedland" for v in body["countries"]) == 1
    assert "Zed State" in body["states"]
    assert "optionstest-tech" in body["technologies"]
    assert "OptionsTest Round" in body["funding_stages"]
    assert body["size_bands"] == ["smb", "mid_market", "enterprise"]
    assert set(body["flags"]) == {flag.value for flag in LeadStatusFlagType}


def test_filter_options_are_capped_and_report_truncation(
    db_session: Session, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a list is longer than the cap it is cut and its name appears in `truncated`."""
    monkeypatch.setattr("app.leads.search.MAX_FILTER_OPTIONS", 2)
    for name in ("Cap A", "Cap B", "Cap C"):
        make_company(db_session, industry=name)
    client = _client(db_session, app, make_user(db_session))

    body = client.get(OPTIONS_URL).json()

    assert len(body["industries"]) == 2 and "industries" in body["truncated"]
    assert MAX_FILTER_OPTIONS == 500  # the real cap is unchanged outside this test


def test_rep_assigned_search_cannot_be_widened_by_request_ids(
    db_session: Session, app: FastAPI
) -> None:
    """Query IDs are ignored, body IDs are rejected, and an ID path cannot expose another Rep."""
    rep = make_user(db_session, role=UserRole.REP, email="assigned.rep@example.com")
    other_rep = make_user(db_session, role=UserRole.REP, email="other.rep@example.com")
    own_lead = make_person(db_session, first_name="Own", owner_id=rep.id)
    other_lead = make_person(db_session, first_name="Other", owner_id=other_rep.id)
    client = _client(db_session, app, rep)

    response = client.post(
        f"{ASSIGNED_URL}?owner_id={other_rep.id}&person_id={other_lead.id}&ids={other_lead.id}",
        json={},
    )
    assert response.status_code == 200
    assert [row["person_id"] for row in response.json()["items"]] == [str(own_lead.id)]

    body_tamper = client.post(
        ASSIGNED_URL,
        json={"owner_id": str(other_rep.id), "person_ids": [str(other_lead.id)]},
    )
    assert body_tamper.status_code == 422
    assert client.post(f"{ASSIGNED_URL}/{other_lead.id}", json={}).status_code == 404


@pytest.mark.parametrize(
    ("status", "done"),
    [("done", True), ("pending", False)],
)
def test_assigned_search_status_uses_contact_history_and_displays_owner_email(
    db_session: Session, app: FastAPI, status: str, done: bool
) -> None:
    """Done requires a Touch; Pending has none, and the row includes the owner's email."""
    rep = make_user(db_session, role=UserRole.REP, email="status.rep@example.com")
    touched = make_person(db_session, first_name="Touched", owner_id=rep.id)
    pending = make_person(db_session, first_name="Pending", owner_id=rep.id)
    make_touch(db_session, person=touched)
    client = _client(db_session, app, rep)

    response = client.post(ASSIGNED_URL, json={"status": status})

    assert response.status_code == 200
    [row] = response.json()["items"]
    expected_person = touched if done else pending
    assert row["person_id"] == str(expected_person.id)
    assert row["done"] is done
    assert row["owner"]["name"] == "status.rep@example.com"


def test_assigned_search_handles_empty_and_reassigned_leads(
    db_session: Session, app: FastAPI
) -> None:
    """Empty owners get no rows; reassigned leads leave the former owner's view."""
    rep = make_user(db_session, role=UserRole.REP)
    other_rep = make_user(db_session, role=UserRole.REP)
    client = _client(db_session, app, rep)

    empty = client.post(ASSIGNED_URL, json={}).json()
    assert (empty["total"], empty["items"]) == (0, [])

    lead = make_person(db_session, first_name="Reassigned", owner_id=rep.id)
    db_session.flush()
    assert client.post(ASSIGNED_URL, json={}).json()["items"][0]["person_id"] == str(lead.id)

    lead.owner_id = other_rep.id
    db_session.flush()
    reassigned = client.post(ASSIGNED_URL, json={}).json()
    assert (reassigned["total"], reassigned["items"]) == (0, [])


def test_deactivated_rep_cannot_read_assigned_leads(db_session: Session, app: FastAPI) -> None:
    """A session belonging to a deactivated Rep is no longer authenticated."""
    rep = make_user(db_session, role=UserRole.REP)
    client = _client(db_session, app, rep)
    rep.is_active = False
    db_session.flush()

    assert client.post(ASSIGNED_URL, json={}).status_code == 401
