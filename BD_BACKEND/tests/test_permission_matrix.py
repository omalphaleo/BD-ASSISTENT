"""Role-by-endpoint permission matrix: every route declares access and the guards enforce it.

Needed as the M1 acceptance test for permissions (m1.md A6): a structural check fails when any
route has no declaration, a behavioural check calls one probe route per capability as each role
against a matrix copied by hand from plan.md section 4 (so changing a grant means editing this
file too), and the real /auth routes plus the 401/403 OpenAPI entries are checked.
"""

from collections.abc import Iterator
from typing import Annotated

import pytest
from csrf_client import CsrfTestClient
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from matrix_routes_m5 import M5_EXPECTED_ROUTES
from matrix_routes_m6_a import M6_A_EXPECTED_ROUTES
from matrix_routes_m6_b import M6_B_EXPECTED_ROUTES
from matrix_routes_m7_a import M7_A_EXPECTED_ROUTES
from matrix_routes_m7_b import M7_B_EXPECTED_ROUTES
from matrix_routes_w1 import W1_EXPECTED_ROUTES
from matrix_routes_w2 import W2_EXPECTED_ROUTES
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services
from app.core.dependencies import NOT_AUTHENTICATED_DETAIL
from app.core.errors import register_error_handlers
from app.core.models import User, UserRole
from app.core.permissions import (
    PERMISSION_DENIED_DETAIL,
    Permission,
    PermissionGuard,
    PublicRoute,
    RouteDeclaration,
    get_route_declaration,
    iter_api_routes,
    public_route,
    require_permission,
)
from app.db import get_session
from app.main import app as real_app

REP, MANAGER, ADMIN = UserRole.REP.value, UserRole.MANAGER.value, UserRole.ADMIN.value
ALL = {REP, MANAGER, ADMIN}

# Hand-written from plan.md section 4 on purpose: deriving it from PERMISSION_ROLES would only
# test the table against itself. Capability -> roles that may use it.
EXPECTED_MATRIX: dict[str, set[str]] = {
    "view_own_profile": ALL,
    "import_leads": ALL,
    "view_own_leads": ALL,
    "view_all_leads": ALL,
    "assign_leads": {MANAGER, ADMIN},
    "view_assigned_import_leads": {ADMIN},
    "fix_quarantine": ALL,
    "discard_quarantine": ALL,
    "set_lead_status_flag": ALL,
    "manage_source_profiles": {ADMIN},
    "manage_import_profiles": ALL,  # D-114
    "review_duplicates": {MANAGER, ADMIN},
    "export_csv": ALL,
    "download_import_files": ALL,
    "create_segment": ALL,
    "create_campaign": {REP},  # M4-0; whether managers and admins may author is open (U21)
    "view_campaigns": ALL,  # M4-0; a rep sees own, others read-only (object-level, not here)
    "edit_draft": {REP, ADMIN},
    "approve_draft": {ADMIN},  # T-222: the admin is the approver
    "request_campaign_approval": {REP},  # T-222; owner-only is object-level
    "reject_drafts": {ADMIN},  # T-222
    "manage_campaign_attachments": {REP, ADMIN},  # T-218; owner-or-admin is object-level
    "view_all_drafts": {MANAGER, ADMIN},
    "operate_campaign": {REP},  # M5-A0; whether managers and admins may operate is open (U21)
    "control_campaign_run": {REP, ADMIN},  # T-337: pause/resume/edit; owner-or-admin: object-level
    "approve_campaign_changes": {ADMIN},  # execution monitor: admin signs off paused-run edits
    "review_setting_override": {ADMIN},  # T-358: admin approves/rejects a campaign's settings
    "view_outbox": ALL,  # M5-A0; a rep sees own, others read-only (object-level, not here)
    "view_dashboard": ALL,  # M5-A0; figures are scoped by role in the service
    "add_opt_out": ALL,
    "view_opt_outs": ALL,
    "add_note": ALL,
    "remove_opt_out": {MANAGER, ADMIN},
    "erase_person": {ADMIN},
    "activate_real_sending": {ADMIN},
    "view_content_config": ALL,
    "edit_content_config": {ADMIN},
    "manage_users": {ADMIN},
    "manage_sending_limits": {ADMIN},
    "view_sending_limits": {REP, ADMIN},  # T-547: rep reads the limits, never writes
    "manage_reference_mappings": {REP, ADMIN},  # T-547: view, add, edit mappings
    "manage_mailboxes": {ADMIN},
    "connect_own_mailbox": {REP, ADMIN},  # M7 (T-471 decision 6): managers never send
    "manage_test_clock": {ADMIN},
    "view_replies": ALL,  # M6-A0; a rep sees own, others read-only (object-level, not here)
    "handle_reply": {REP},  # M6-A0, D-105; sending rep or lead owner is object-level
    "simulate_reply": {ADMIN},  # M6-A0 decision 2: mock sender only, under Dev testing
    "manage_reply_settings": {ADMIN},  # M6-A0, D-094
}

# What each M1 to M3 route must declare today: "public" or the capability value. M4 routes are
# listed in the two lane files instead (tests/matrix_routes_w1.py and matrix_routes_w2.py), so
# no M4 endpoint PR edits this file.
M1_TO_M3_REAL_ROUTES = {
    ("GET", "/health"): "public",
    ("POST", "/auth/login"): "public",
    ("POST", "/auth/logout"): "public",
    ("GET", "/auth/me"): "view_own_profile",
    ("POST", "/auth/change-password"): "view_own_profile",  # A7: also open to a pending reset
    ("GET", "/users/me"): "view_own_profile",
    ("GET", "/users"): "manage_users",
    ("POST", "/users"): "manage_users",
    ("PATCH", "/users/{user_id}"): "manage_users",
    ("POST", "/users/{user_id}/resend-invite"): "manage_users",  # A7
    ("POST", "/users/{user_id}/deactivate"): "manage_users",
    ("POST", "/users/{user_id}/reactivate"): "manage_users",
    ("GET", "/users/view-access"): "manage_users",
    ("PUT", "/users/view-access"): "manage_users",
    ("DELETE", "/users/view-access"): "manage_users",
    # M2-A1: import endpoints. Whose imports a user may see is an object-level rule in
    # imports.access (tests/test_import_upload.py), not part of this role matrix.
    ("POST", "/imports/upload"): "import_leads",
    ("GET", "/imports/{import_id}"): "import_leads",
    ("POST", "/imports/{import_id}/worksheet"): "import_leads",
    # M2-A2: mapping, preview and estimate. Saving a mapping as a profile default is admin-only.
    ("GET", "/imports/target-fields"): "import_leads",
    ("GET", "/imports/profiles"): "import_leads",
    ("PUT", "/imports/{import_id}/profile"): "import_leads",
    ("GET", "/imports/{import_id}/mapping"): "import_leads",
    ("PUT", "/imports/{import_id}/mapping"): "import_leads",
    ("POST", "/imports/{import_id}/mapping/save-as-default"): "manage_import_profiles",
    ("GET", "/imports/{import_id}/preview"): "import_leads",
    ("GET", "/imports/{import_id}/estimate"): "import_leads",
    # M2-A3: start the background import and read its progress.
    ("POST", "/imports/{import_id}/start"): "import_leads",
    ("GET", "/imports/{import_id}/progress"): "import_leads",
    # M2-A4: source-owner assignment (D-075) and the separate admin-only assigned-lead view.
    ("GET", "/imports/assignable-users"): "assign_leads",
    ("GET", "/imports/{import_id}/unmatched-owners"): "assign_leads",
    ("GET", "/imports/{import_id}/assigned-leads"): "view_assigned_import_leads",
    ("POST", "/imports/{import_id}/assign-owner"): "assign_leads",
    # M2-A5: report, change summary and CSV downloads (D-050, D-111).
    ("GET", "/imports"): "import_leads",
    ("GET", "/imports/{import_id}/report"): "import_leads",
    ("GET", "/imports/{import_id}/changes"): "import_leads",
    # ("GET", "/imports") above is also the upload history; reps see own, others all (object-level)
    ("GET", "/imports/{import_id}/download/rows.csv"): "download_import_files",
    ("GET", "/imports/{import_id}/download/failed-rows.csv"): "download_import_files",
    ("GET", "/imports/{import_id}/download/changes.csv"): "download_import_files",
    # M2-A6 / D-114: every role lists, creates and trims profiles; rename/deactivate is admin-only.
    ("GET", "/source-profiles"): "manage_import_profiles",
    ("POST", "/source-profiles"): "manage_import_profiles",
    ("GET", "/source-profiles/{profile_id}"): "manage_import_profiles",
    ("PATCH", "/source-profiles/{profile_id}"): "manage_reference_mappings",
    ("POST", "/source-profiles/{profile_id}/remove-columns"): "manage_import_profiles",
    # M2-B2: quarantine endpoints. Any BD user may list, fix and release (D-107); discard is
    # further limited to the importer, a manager or an admin inside leads.quarantine
    # (tests/test_leads_quarantine.py), which this role matrix does not model.
    ("POST", "/search/leads"): "view_all_leads",  # M3-A2, D-001, D-026
    ("POST", "/search/assigned"): "view_all_leads",  # Rep self-scoped Leads view
    ("GET", "/search/filter-options"): "view_all_leads",  # M3-A2
    ("POST", "/search/leads/export.csv"): "export_csv",  # M3-A5, D-087
    ("POST", "/search/nl-interpret"): "view_all_leads",  # M3-A6, plan section 9
    ("GET", "/segments"): "view_all_leads",  # M3-A4, D-098
    ("POST", "/segments"): "create_segment",  # M3-A4, D-098
    ("PATCH", "/segments/{segment_id}"): "create_segment",  # M3-A4; owner re-checked in service
    ("DELETE", "/segments/{segment_id}"): "create_segment",  # M3-A4; owner re-checked in service
    ("GET", "/quarantine"): "fix_quarantine",
    ("GET", "/quarantine/{record_id}"): "fix_quarantine",
    ("PATCH", "/quarantine/{record_id}"): "fix_quarantine",
    ("POST", "/quarantine/{record_id}/release"): "fix_quarantine",
    ("POST", "/quarantine/{record_id}/discard"): "discard_quarantine",
    # M2-B5: duplicate review (manager and admin only, D-108).
    ("GET", "/duplicates"): "review_duplicates",
    ("GET", "/duplicates/{candidate_id}"): "review_duplicates",
    ("POST", "/duplicates/{candidate_id}/merge"): "review_duplicates",
    ("POST", "/duplicates/{candidate_id}/not-duplicate"): "review_duplicates",
    # M2-B6, T-547: industry and state mappings (rep and admin).
    ("GET", "/reference-mappings/industries"): "manage_reference_mappings",
    ("POST", "/reference-mappings/industries"): "manage_reference_mappings",
    ("PATCH", "/reference-mappings/industries/{mapping_id}"): "manage_reference_mappings",
    ("GET", "/reference-mappings/states"): "manage_reference_mappings",
    ("POST", "/reference-mappings/states"): "manage_reference_mappings",
    ("PATCH", "/reference-mappings/states/{mapping_id}"): "manage_reference_mappings",
    # M3-B1: opt-outs (list and add for every role, remove for manager and admin, D-066, D-067).
    ("GET", "/opt-outs"): "view_opt_outs",
    ("POST", "/opt-outs"): "add_opt_out",
    ("POST", "/opt-outs/{opt_out_id}/remove"): "remove_opt_out",
    # M3-B2: lead status flags (every role, D-101).
    ("GET", "/people/{person_id}/flags"): "view_all_leads",
    ("POST", "/people/{person_id}/flags"): "set_lead_status_flag",
    ("DELETE", "/people/{person_id}/flags/{flag_type}"): "set_lead_status_flag",
    # M3-B3: assignment and the Unassigned pool (manager and admin, D-075).
    ("GET", "/people/unassigned"): "assign_leads",
    ("POST", "/people/owner"): "assign_leads",
    ("POST", "/people/{person_id}/owner"): "assign_leads",
    # M3-B4: notes, contact history and the same-account note (every role, D-026, D-027).
    ("GET", "/people/{person_id}/notes"): "view_all_leads",
    ("POST", "/people/{person_id}/notes"): "add_note",
    ("GET", "/people/{person_id}/contact-history"): "view_all_leads",
    ("GET", "/people/{person_id}/same-account"): "view_all_leads",
    # M3-B5: lead and company pages (every role). M3-B6: erase person (admin only, D-099).
    ("GET", "/people/{person_id}"): "view_all_leads",
    ("GET", "/people/{person_id}/timeline"): "view_all_leads",
    ("POST", "/people/{person_id}/erase"): "erase_person",
    ("GET", "/people/{person_id}/eligibility"): "view_all_leads",  # M3-B7, D-066, D-073
    ("GET", "/companies/{company_id}"): "view_all_leads",
    ("GET", "/companies/{company_id}/people"): "view_all_leads",
}

# Every route the real app must declare: the old set plus each M4 lane's own set.
EXPECTED_REAL_ROUTES = {
    **M1_TO_M3_REAL_ROUTES,
    **W1_EXPECTED_ROUTES,
    **W2_EXPECTED_ROUTES,
    **M5_EXPECTED_ROUTES,
    **M6_A_EXPECTED_ROUTES,
    **M6_B_EXPECTED_ROUTES,
    **M7_A_EXPECTED_ROUTES,
    **M7_B_EXPECTED_ROUTES,
}


def _override_session(app: FastAPI, session: Session) -> None:
    """Make every dependency in the app use the test's rolled-back database session."""

    def override() -> Iterator[Session]:
        yield session

    app.dependency_overrides[get_session] = override


def _make_user(session: Session, role: UserRole) -> User:
    """Insert a synthetic active user with the given role."""
    user = User(email=f"{role.value}@example.com", password_hash="not-a-real-hash", role=role)
    session.add(user)
    session.flush()
    return user


def _client_for(session: Session, app: FastAPI, user: User | None) -> TestClient:
    """Return a client for the app, signed in as the user (anonymous when user is None)."""
    client = CsrfTestClient(app)
    if user is not None:
        token, _ = services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _add_probe(app: FastAPI, permission: Permission) -> None:
    """Add GET /probe/<capability>, a stand-in route guarded only by that capability."""

    @app.get(f"/probe/{permission.value}")
    def probe(_user: Annotated[User, Depends(require_permission(permission))]) -> dict[str, str]:
        """Stand-in endpoint: reaching the body proves the guard let the caller through."""
        return {"ok": "yes"}


@pytest.fixture
def probe_app(db_session: Session) -> FastAPI:
    """A throwaway app with one guarded probe route per capability, on the test database."""
    app = FastAPI()
    register_error_handlers(app)
    for permission in Permission:
        _add_probe(app, permission)
    _override_session(app, db_session)
    return app


@pytest.fixture
def real_app_client_factory(db_session: Session) -> Iterator[None]:
    """Point the real app at the test database session; undone after the test."""
    _override_session(real_app, db_session)
    yield
    real_app.dependency_overrides.clear()


def test_expected_matrix_lists_every_capability() -> None:
    """The hand-written matrix and the Permission enum name the same capabilities."""
    assert set(EXPECTED_MATRIX) == {permission.value for permission in Permission}


@pytest.mark.parametrize("permission", list(Permission), ids=lambda p: p.value)
@pytest.mark.parametrize("role", list(UserRole), ids=lambda r: r.value)
def test_role_gets_200_or_403_exactly_as_the_matrix_says(
    probe_app: FastAPI, db_session: Session, permission: Permission, role: UserRole
) -> None:
    """Each role reaches a capability's probe route (200) only if plan.md grants it, else 403."""
    client = _client_for(db_session, probe_app, _make_user(db_session, role))

    response = client.get(f"/probe/{permission.value}")

    if role.value in EXPECTED_MATRIX[permission.value]:
        assert response.status_code == 200
    else:
        assert response.status_code == 403
        assert response.json() == {"detail": PERMISSION_DENIED_DETAIL}


@pytest.mark.parametrize("permission", list(Permission), ids=lambda p: p.value)
def test_anonymous_gets_401_not_403(
    probe_app: FastAPI, db_session: Session, permission: Permission
) -> None:
    """Nobody signed in: 401 for every capability (authentication is checked before 403)."""
    response = _client_for(db_session, probe_app, None).get(f"/probe/{permission.value}")

    assert response.status_code == 401
    assert response.json() == {"detail": NOT_AUTHENTICATED_DETAIL}


def test_disabled_user_gets_401_even_with_a_granted_capability(
    probe_app: FastAPI, db_session: Session
) -> None:
    """A deactivated admin's session is rejected with 401 before any capability check."""
    admin = _make_user(db_session, UserRole.ADMIN)
    client = _client_for(db_session, probe_app, admin)
    db_session.execute(update(User).where(User.id == admin.id).values(is_active=False))

    response = client.get(f"/probe/{Permission.MANAGE_USERS.value}")

    assert response.status_code == 401


def test_every_real_route_declares_exactly_one_access_rule() -> None:
    """Structural: no route in the real app is missing a declaration or declares both kinds."""
    routes = list(iter_api_routes(real_app))
    assert routes, "the real app exposes no API routes; the walk is broken"
    for route in routes:
        assert get_route_declaration(route).is_valid, f"{route.methods} {route.path} undeclared"


def test_real_routes_declare_what_the_matrix_expects() -> None:
    """Role by endpoint: each existing route is public or guarded by the expected capability."""
    declared: dict[tuple[str, str], str] = {}
    for route in iter_api_routes(real_app):
        declaration = get_route_declaration(route)
        label = "public" if declaration.public else declaration.permissions[0].value
        for method in route.methods:
            declared[(method, route.path)] = label

    assert declared == EXPECTED_REAL_ROUTES


def test_no_route_is_claimed_by_two_expected_sets() -> None:
    """The M1-M3 set and the two M4 lane sets never list the same (method, path) twice."""
    sets = [
        M1_TO_M3_REAL_ROUTES,
        W1_EXPECTED_ROUTES,
        W2_EXPECTED_ROUTES,
        M5_EXPECTED_ROUTES,
        M6_A_EXPECTED_ROUTES,
        M6_B_EXPECTED_ROUTES,
        M7_A_EXPECTED_ROUTES,
        M7_B_EXPECTED_ROUTES,
    ]
    total = sum(len(route_set) for route_set in sets)
    assert len(EXPECTED_REAL_ROUTES) == total


def test_a_route_without_a_declaration_is_detected() -> None:
    """The structural check flags a route with no guard, and one that is public and guarded."""
    app = FastAPI()

    @app.get("/forgotten")
    def forgotten() -> None:
        """A route someone forgot to protect."""

    @app.get("/both", dependencies=[Depends(public_route)])
    def both(_user: Annotated[User, Depends(require_permission(Permission.MANAGE_USERS))]) -> None:
        """A contradictory route: declared public and guarded."""

    by_path = {route.path: get_route_declaration(route) for route in iter_api_routes(app)}

    assert by_path["/forgotten"] == RouteDeclaration(public=False, permissions=())
    assert not by_path["/forgotten"].is_valid
    assert not by_path["/both"].is_valid


def test_canary_fastapi_still_exposes_the_guards_on_dependant() -> None:
    """Canary: if a FastAPI upgrade hides guards from route.dependant, fail loudly here."""
    app = FastAPI()

    @app.get("/guarded")
    def guarded(
        _user: Annotated[User, Depends(require_permission(Permission.ERASE_PERSON))],
    ) -> None:
        """Guarded stand-in route."""

    @app.get("/open", dependencies=[Depends(public_route)])
    def open_route() -> None:
        """Public stand-in route."""

    routes = {route.path: route for route in iter_api_routes(app)}
    calls = lambda route: [sub.call for sub in route.dependant.dependencies]  # noqa: E731

    assert any(isinstance(call, PermissionGuard) for call in calls(routes["/guarded"]))
    assert any(isinstance(call, PublicRoute) for call in calls(routes["/open"]))


@pytest.mark.usefixtures("real_app_client_factory")
@pytest.mark.parametrize("role", list(UserRole), ids=lambda r: r.value)
def test_real_auth_me_works_for_every_role(db_session: Session, role: UserRole) -> None:
    """Log in as each role: GET /auth/me returns that user's own role."""
    client = _client_for(db_session, real_app, _make_user(db_session, role))

    response = client.get("/auth/me")

    assert response.status_code == 200
    assert response.json()["role"] == role.value


@pytest.mark.usefixtures("real_app_client_factory")
def test_real_auth_me_requires_sign_in(db_session: Session) -> None:
    """GET /auth/me with no cookie is 401 with the fixed body."""
    response = _client_for(db_session, real_app, None).get("/auth/me")

    assert response.status_code == 401
    assert response.json() == {"detail": NOT_AUTHENTICATED_DETAIL}


def test_openapi_documents_401_and_403_only_on_guarded_routes() -> None:
    """OpenAPI lists 401/403 (ErrorResponse) for /auth/me; public routes get no 401, and a
    403 only where the CSRF check applies (the public POST routes)."""
    schema = real_app.openapi()
    paths = schema["paths"]

    me_responses = paths["/auth/me"]["get"]["responses"]
    assert {"401", "403"} <= set(me_responses)
    expected_ref = {"$ref": "#/components/schemas/ErrorResponse"}
    assert me_responses["403"]["content"]["application/json"]["schema"] == expected_ref
    assert "ErrorResponse" in schema["components"]["schemas"]
    assert not {"401", "403"} & set(paths["/health"]["get"]["responses"])
    for public_path in ("/auth/login", "/auth/logout"):
        responses = paths[public_path]["post"]["responses"]
        assert "401" not in responses
        assert responses["403"]["content"]["application/json"]["schema"] == expected_ref
