"""Tests for the per-campaign sending-settings override and the "0,3,7" cadence (T-358).

Needed because a rep's custom limits must never take effect (or let a campaign launch) before an
admin approves them, drafting must stay usable meanwhile, the cadence must schedule each follow-up
relative to the previous step, and only the right roles may change or decide an override. Runs on
a real PostgreSQL with synthetic users and leads; sign-in uses a real session cookie.
"""

from collections.abc import Iterator
from dataclasses import asdict
from datetime import time

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import RecordingSequenceQueue
from factories.core import make_user
from factories.leads import make_company, make_person, make_person_email
from factories.outreach import make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.api import get_sequence_queue
from app.campaigns.models import Campaign, CampaignStatus, EmailDraft, SettingOverrideStatus
from app.campaigns.setting_override import (
    InvalidSequenceDayGapsError,
    cumulative_day_offsets,
    parse_sequence_day_gaps,
)
from app.config import get_settings
from app.content.models import EmailStructureStep
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.notifications.models import Notification, NotificationType
from app.outreach import campaign_control, campaign_settings, settings
from app.outreach.calendar import follow_up_due, load_zone
from app.outreach.campaign_control import estimate_campaign
from app.outreach.campaign_settings import (
    SettingOverrideBlockedError,
    get_effective_campaign_settings,
)
from app.outreach.models import OutreachMessage
from app.outreach.planning import resolve_campaign_mailbox

INDIA = load_zone("Asia/Kolkata")
CUSTOM = {"max_per_day": 12, "max_per_hour": 4, "sequence_day_gaps": "0,2,5"}


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session; draft jobs are recorded, not run."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_sequence_queue] = RecordingSequenceQueue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _admin(session: Session) -> User:
    """A synthetic active admin (the one who gets the alert)."""
    return make_user(session, role=UserRole.ADMIN)


def _url(campaign: Campaign, suffix: str = "") -> str:
    """The settings-override URL of a campaign."""
    return f"/campaigns/{campaign.id}/settings-override{suffix}"


def _approved_override(db: Session, campaign: Campaign, values: dict[str, object]) -> None:
    """Request and approve an override through the services (the admin is created on the fly)."""
    owner = db.get(User, campaign.owner_id)
    campaign_settings.set_override(db, owner, campaign.id, values, "needs a slower pace")
    campaign_settings.approve_override(db, _admin(db), campaign.id)


# --- cadence parsing ---


def test_parse_sequence_day_gaps_reads_relative_gaps_and_cumulative_offsets() -> None:
    """ "0,3,7" is gaps [0, 3, 7] and lands on days 0, 3 and 10 from launch."""
    gaps = parse_sequence_day_gaps("0,3,7")
    assert gaps == [0, 3, 7]
    assert cumulative_day_offsets(gaps) == [0, 3, 10]


@pytest.mark.parametrize(
    "raw",
    ["1,3,7", "0,-2,5", "0,3", "0,3,7,9,12", "0,0,7", "0,3,0", "a,b,c", "", "0, 3, 7", "0,3,999"],
)
def test_parse_sequence_day_gaps_rejects_malformed_cadences(raw: str) -> None:
    """A non-zero first value, negatives, a wrong count, zero gaps or junk are all rejected."""
    with pytest.raises(InvalidSequenceDayGapsError):
        parse_sequence_day_gaps(raw)


def test_admin_can_save_a_global_cadence_and_an_invalid_one_is_refused(
    db_session: Session,
) -> None:
    """The global form accepts "0,2,5" and rejects "1,3,7" with a fixed message."""
    admin = _admin(db_session)
    values = asdict(settings.read_sending_limits(db_session)) | {"sequence_day_gaps": "0,2,5"}
    versions = settings.get_limits(db_session, admin).versions
    saved = settings.update_limits(db_session, admin, values, versions)
    assert saved.limits.sequence_day_gaps == "0,2,5"
    with pytest.raises(settings.SettingsValidationError):
        settings.update_limits(
            db_session,
            admin,
            values | {"sequence_day_gaps": "1,3,7"},
            settings.get_limits(db_session, admin).versions,
        )


# --- creating a campaign with custom settings ---


def test_create_with_custom_settings_is_pending_alerts_admins_and_allows_drafting(
    db_session: Session, app: FastAPI
) -> None:
    """A custom value saves the override as pending, audits it, alerts the admin, and the rep can
    still submit the campaign for drafting."""
    admin = _admin(db_session)
    rep = make_user(db_session)
    person = make_person(db_session, company_id=make_company(db_session).id)
    make_person_email(db_session, person=person)
    client = _client(db_session, app, rep)
    response = client.post(
        "/campaigns",
        json={
            "name": "Custom pace",
            "person_ids": [str(person.id)],
            "custom_settings": CUSTOM,
            "setting_override_reason": "small, careful batch",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["setting_override_status"] == "pending_approval"
    assert body["custom_settings"]["sequence_day_gaps"] == "0,2,5"
    assert body["custom_settings"]["max_per_day"] == 12
    alerts = db_session.scalars(
        select(Notification).where(
            Notification.user_id == admin.id,
            Notification.type == NotificationType.OVERRIDE_REQUESTED,
        )
    ).all()
    assert len(alerts) == 1
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "campaign.settings_override_requested")
    ).all()
    assert len(audit) == 1
    # Drafting is not blocked by the pending override.
    submit = client.post(f"/campaigns/{body['id']}/submit")
    assert submit.status_code == 200


def test_create_with_default_values_needs_no_approval(db_session: Session, app: FastAPI) -> None:
    """Custom settings equal to the global ones leave the campaign on defaults (no status)."""
    rep = make_user(db_session)
    person = make_person(db_session, company_id=make_company(db_session).id)
    make_person_email(db_session, person=person)
    defaults = settings.read_sending_limits(db_session)
    response = _client(db_session, app, rep).post(
        "/campaigns",
        json={
            "name": "Same as global",
            "person_ids": [str(person.id)],
            "custom_settings": {"max_per_day": defaults.mailbox_daily_cap},
        },
    )
    assert response.status_code == 201
    assert response.json()["setting_override_status"] is None


@pytest.mark.parametrize(
    "bad", [{"sequence_day_gaps": "1,3,7"}, {"max_per_day": 0}, {"nope": 1}, {"max_per_hour": 999}]
)
def test_create_with_invalid_custom_settings_is_422(
    db_session: Session, app: FastAPI, bad: dict[str, object]
) -> None:
    """A bad cadence, an out-of-range cap or an unknown key is refused with 422 and problems."""
    rep = make_user(db_session)
    person = make_person(db_session, company_id=make_company(db_session).id)
    make_person_email(db_session, person=person)
    response = _client(db_session, app, rep).post(
        "/campaigns", json={"name": "Bad", "person_ids": [str(person.id)], "custom_settings": bad}
    )
    assert response.status_code == 422
    assert response.json()["problems"]


# --- the launch gate ---


@pytest.mark.parametrize("decision", ["pending", "rejected"])
def test_start_is_blocked_while_the_override_is_pending_or_rejected(
    db_session: Session, app: FastAPI, decision: str
) -> None:
    """Launch answers 409 settings_override_blocked until an admin approves; nothing is queued."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    admin = _admin(db_session)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, None)
    if decision == "rejected":
        campaign_settings.reject_override(db_session, admin, campaign.id, "too slow")
    response = _client(db_session, app, owner).post(f"/campaigns/{campaign.id}/start")
    assert response.status_code == 409
    assert response.json()["code"] == "settings_override_blocked"
    assert db_session.scalars(select(OutreachMessage)).all() == []
    with pytest.raises(SettingOverrideBlockedError):
        campaign_control.start_campaign(db_session, owner, campaign.id)


def test_approved_override_launches_and_schedules_with_its_cadence(db_session: Session) -> None:
    """After approval the launch works and uses "0,2,5": step 2 is +2 days after step 1 and step 3
    is +5 days after step 2."""
    campaign = make_startable_campaign(db_session)
    _approved_override(db_session, campaign, CUSTOM)
    owner = db_session.get(User, campaign.owner_id)
    campaign_control.start_campaign(db_session, owner, campaign.id)
    by_step = {
        db_session.get(EmailDraft, m.draft_id).step: m.planned_for
        for m in db_session.scalars(select(OutreachMessage))
    }
    second = by_step[EmailStructureStep.FOLLOW_UP_1]
    assert second == follow_up_due(by_step[EmailStructureStep.FIRST_EMAIL], 2, INDIA, time(9, 0))
    assert by_step[EmailStructureStep.FOLLOW_UP_2] == follow_up_due(second, 5, INDIA, time(9, 0))


def test_reverting_to_defaults_clears_the_override_and_unblocks_launch(
    db_session: Session, app: FastAPI
) -> None:
    """DELETE clears the pending override (audited) and the campaign then launches."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, None)
    client = _client(db_session, app, owner)
    assert client.delete(_url(campaign)).status_code == 200
    db_session.refresh(campaign)
    assert campaign.setting_override_status is None
    assert campaign.custom_settings_json is None
    assert db_session.scalars(
        select(AuditLog).where(AuditLog.action == "campaign.settings_override_cleared")
    ).all()
    assert client.post(f"/campaigns/{campaign.id}/start").status_code == 200


# --- review flow and RBAC ---


def test_admin_approves_and_the_rep_is_told(db_session: Session, app: FastAPI) -> None:
    """Approve moves pending to approved, records the reviewer and alerts the owner."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    admin = _admin(db_session)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, "note")
    response = _client(db_session, app, admin).post(_url(campaign, "/approve"), json={})
    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    db_session.refresh(campaign)
    assert campaign.setting_reviewed_by_id == admin.id
    assert campaign.setting_reviewed_at is not None
    assert db_session.scalars(
        select(Notification).where(
            Notification.user_id == owner.id, Notification.type == NotificationType.OVERRIDE_DECIDED
        )
    ).all()


def test_admin_can_approve_a_corrected_version_of_the_request(
    db_session: Session, app: FastAPI
) -> None:
    """Approve with custom_settings stores the admin's values over the request and audits keys."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, "note")
    response = _client(db_session, app, _admin(db_session)).post(
        _url(campaign, "/approve"), json={"custom_settings": {"max_per_day": 20}}
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    db_session.refresh(campaign)
    stored = campaign.custom_settings_json
    # The admin's key changed; the keys the admin left out keep the rep's requested values.
    assert (stored["max_per_day"], stored["max_per_hour"]) == (20, 4)
    assert stored["sequence_day_gaps"] == "0,2,5"
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "campaign.settings_override_approved")
    ).one()
    assert audit.summary["admin_changed_keys"] == ["max_per_day"]


def test_admin_correction_that_is_invalid_is_422_and_nothing_is_approved(
    db_session: Session, app: FastAPI
) -> None:
    """An out-of-range admin value is a 422; the request stays pending with its old values."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, "note")
    response = _client(db_session, app, _admin(db_session)).post(
        _url(campaign, "/approve"), json={"custom_settings": {"max_per_hour": 0}}
    )
    assert response.status_code == 422
    db_session.refresh(campaign)
    assert campaign.setting_override_status is SettingOverrideStatus.PENDING_APPROVAL
    assert campaign.custom_settings_json["max_per_hour"] == 4


def test_reject_needs_a_note_then_the_rep_can_re_request(db_session: Session, app: FastAPI) -> None:
    """A rejection without a note is 422; with one it is stored; the rep re-requests (pending)."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    admin_client = _client(db_session, app, _admin(db_session))
    rep_client = _client(db_session, app, owner)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, None)
    assert admin_client.post(_url(campaign, "/reject"), json={"note": "  "}).status_code == 422
    rejected = admin_client.post(_url(campaign, "/reject"), json={"note": "cap too low"})
    assert rejected.status_code == 200
    assert rejected.json()["review_note"] == "cap too low"
    again = rep_client.put(_url(campaign), json={"custom_settings": CUSTOM, "reason": "retry"})
    assert again.status_code == 200
    assert again.json()["status"] == "pending_approval"
    assert again.json()["review_note"] is None


def test_only_the_owner_rep_can_set_or_clear_an_override(db_session: Session, app: FastAPI) -> None:
    """Another rep gets 404, a manager and an admin get 403 on PUT and DELETE."""
    campaign = make_startable_campaign(db_session)
    body = {"custom_settings": CUSTOM}
    other_rep = _client(db_session, app, make_user(db_session))
    assert other_rep.put(_url(campaign), json=body).status_code == 404
    for role in (UserRole.MANAGER, UserRole.ADMIN):
        client = _client(db_session, app, make_user(db_session, role=role))
        assert client.put(_url(campaign), json=body).status_code == 403
        assert client.delete(_url(campaign)).status_code == 403


def test_only_an_admin_can_approve_or_reject(db_session: Session, app: FastAPI) -> None:
    """A rep (even the owner) and a manager get 403 on approve and reject."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, None)
    for user in (owner, make_user(db_session, role=UserRole.MANAGER)):
        client = _client(db_session, app, user)
        assert client.post(_url(campaign, "/approve"), json={}).status_code == 403
        assert client.post(_url(campaign, "/reject"), json={"note": "no"}).status_code == 403
    db_session.refresh(campaign)
    assert campaign.setting_override_status is SettingOverrideStatus.PENDING_APPROVAL


def test_a_rep_can_read_the_global_defaults_but_a_manager_cannot(
    db_session: Session, app: FastAPI
) -> None:
    """The prefill endpoint gives a rep the cadence and its day offsets; a manager gets 403."""
    rep_response = _client(db_session, app, make_user(db_session)).get(
        "/campaigns/sending-defaults"
    )
    assert rep_response.status_code == 200
    assert rep_response.json()["global_settings"]["sequence_day_gaps"] == "0,3,7"
    assert rep_response.json()["global_day_offsets"] == [0, 3, 10]
    manager = make_user(db_session, role=UserRole.MANAGER)
    assert _client(db_session, app, manager).get("/campaigns/sending-defaults").status_code == 403


def test_only_an_admin_can_edit_the_global_cadence(db_session: Session, app: FastAPI) -> None:
    """A rep cannot PUT the global limits (403), so no rep can change the default cadence."""
    rep = make_user(db_session)
    state = settings.read_sending_limits(db_session)
    response = _client(db_session, app, rep).put(
        "/sending/limits",
        json={"values": asdict(state) | {"sequence_day_gaps": "0,2,5"}, "versions": {}},
    )
    assert response.status_code == 403


def test_override_cannot_change_after_launch(db_session: Session) -> None:
    """Once running, a new override request is refused (SettingOverrideStateError)."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    campaign_control.start_campaign(db_session, owner, campaign.id)
    with pytest.raises(campaign_settings.SettingOverrideStateError):
        campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, None)


# --- effective settings ---


def test_effective_settings_merge_only_an_approved_override(db_session: Session) -> None:
    """Pending is ignored; approved replaces only the six overridable values; compliance limits
    (cooling-off, contact limit, minimum gap) always stay global."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    global_limits = settings.read_sending_limits(db_session)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, None)
    assert get_effective_campaign_settings(db_session, campaign) == global_limits
    campaign_settings.approve_override(db_session, _admin(db_session), campaign.id)
    effective = get_effective_campaign_settings(db_session, campaign)
    assert (effective.mailbox_daily_cap, effective.mailbox_hourly_cap) == (12, 4)
    assert effective.sequence_day_gaps == "0,2,5"
    assert effective.cooling_off_days == global_limits.cooling_off_days
    assert effective.person_contact_limit == global_limits.person_contact_limit
    assert effective.min_gap_business_days == global_limits.min_gap_business_days


def test_estimate_uses_the_approved_cadence(db_session: Session) -> None:
    """A shorter approved cadence shortens the estimated sequence length."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    # estimate is read-only for the rep as well (VIEW_OUTBOX covers reps).
    default_days = estimate_campaign(db_session, owner, campaign.id).sequence_calendar_days
    _approved_override(db_session, campaign, {"sequence_day_gaps": "0,1,2"})
    short_days = estimate_campaign(db_session, owner, campaign.id).sequence_calendar_days
    assert short_days < default_days


def test_resolve_mailbox_still_works_with_a_pending_override(db_session: Session) -> None:
    """A pending override changes nothing about drafting-time lookups such as the mailbox."""
    campaign = make_startable_campaign(db_session)
    owner = db_session.get(User, campaign.owner_id)
    campaign_settings.set_override(db_session, owner, campaign.id, CUSTOM, None)
    assert db_session.get(Campaign, campaign.id).status is CampaignStatus.APPROVED
    assert resolve_campaign_mailbox(db_session, campaign) is not None
