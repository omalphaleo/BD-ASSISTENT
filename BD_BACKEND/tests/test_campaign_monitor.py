"""Tests of the campaign execution monitor: send gap, pause/edit/approve/resume gate, read routes.

Needed because the monitor's rules (a 25-30 s gap between sends, an edit after pause forcing admin
approval, resume never re-sending an already sent email, role-scoped buttons) must hold on a real
PostgreSQL, not only in the screen. Users and campaigns are synthetic; sessions are real cookies.
"""

import random
from collections.abc import Iterator
from datetime import timedelta

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import FakeDraftingEngine
from factories.core import make_user
from factories.outreach import make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign, CampaignStatus
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.outreach.control_api import get_monitor_engine
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.throttle import (
    SEND_GAP_MAX_SECONDS,
    SEND_GAP_MIN_SECONDS,
    SLOT_HORIZON,
    next_gap_slot,
)

SUBJECT = "Corrected subject"
BODY = "Corrected body text."


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    # The approval re-runs the nine checks; the fake engine stands in for the validators, which
    # need configured email structures that these queue-focused tests do not seed.
    real_app.dependency_overrides[get_monitor_engine] = lambda: FakeDraftingEngine()
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _running(db: Session, app: FastAPI) -> tuple[Campaign, TestClient]:
    """A started campaign (3 queued emails) and the owner's client."""
    campaign = make_startable_campaign(db)
    owner = db.get(User, campaign.owner_id)
    client = _client(db, app, owner)
    assert client.post(f"/campaigns/{campaign.id}/start").status_code == 200
    return campaign, client


def _messages(db: Session, campaign: Campaign) -> list[OutreachMessage]:
    """The campaign's queue rows, in a stable order."""
    return list(
        db.scalars(
            select(OutreachMessage)
            .where(OutreachMessage.campaign_id == campaign.id)
            .order_by(OutreachMessage.planned_for, OutreachMessage.id)
        )
    )


def _mark_sent(db: Session, message: OutreachMessage, sent_at) -> None:
    """Pretend the sender delivered this email (the sender itself is tested elsewhere)."""
    message.status = OutreachMessageStatus.SENT
    message.scheduled_for = sent_at
    message.sent_at = sent_at
    db.flush()


# --- send gap ---------------------------------------------------------------------------------


def test_gap_slot_is_now_when_the_mailbox_was_idle(db_session: Session, app: FastAPI) -> None:
    """No recent send on the mailbox: the next email may go right now."""
    campaign, _ = _running(db_session, app)
    first = _messages(db_session, campaign)[0]
    current = now()  # read once: the clock moves between two now() calls
    _mark_sent(db_session, first, current - timedelta(hours=1))
    assert next_gap_slot(db_session, first.mailbox_id, current) == current


def test_gap_slot_waits_25_to_30_seconds_after_the_last_send(
    db_session: Session, app: FastAPI
) -> None:
    """A send just now pushes the next slot 25-30 s ahead; the exact value is the injected one."""
    campaign, _ = _running(db_session, app)
    first = _messages(db_session, campaign)[0]
    current = now()
    _mark_sent(db_session, first, current)
    for seed in range(20):
        slot = next_gap_slot(db_session, first.mailbox_id, current, rng=random.Random(seed))
        assert slot is not None
        gap = (slot - current).total_seconds()
        assert SEND_GAP_MIN_SECONDS <= gap <= SEND_GAP_MAX_SECONDS


def test_a_send_days_ahead_does_not_block_the_gap_slot(db_session: Session, app: FastAPI) -> None:
    """A follow-up already recorded days from now is ignored: the next email still gets a slot."""
    campaign, _ = _running(db_session, app)
    first = _messages(db_session, campaign)[0]
    current = now()
    _mark_sent(db_session, first, current + timedelta(days=3))
    assert next_gap_slot(db_session, first.mailbox_id, current) == current


def test_gap_slot_is_none_when_it_lies_beyond_the_horizon(
    db_session: Session, app: FastAPI
) -> None:
    """A slot already reserved far ahead leaves no room this tick: the message waits."""
    campaign, _ = _running(db_session, app)
    first = _messages(db_session, campaign)[0]
    current = now()
    _mark_sent(db_session, first, current + SLOT_HORIZON)
    assert next_gap_slot(db_session, first.mailbox_id, current) is None


# --- pause, edit, approve, resume -------------------------------------------------------------


def test_edit_forces_admin_approval_and_resume_stays_blocked(
    db_session: Session, app: FastAPI
) -> None:
    """Paused -> edit -> pending approval: resume answers 409 approval_pending until an admin
    approves, then resume works and the campaign is running again."""
    campaign, client = _running(db_session, app)
    assert (
        client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"}).json()[
            "held_messages"
        ]
        == 3
    )
    target = _messages(db_session, campaign)[0]

    edited = client.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}",
        json={"subject": SUBJECT, "body": BODY, "change_reason": "Test edit"},
    )
    assert edited.status_code == 200
    assert edited.json() == {"status": "paused", "changed_fields": ["subject", "body"]}

    # Recorded but not submitted: resume is refused until an admin approves (T-253).
    unsubmitted = client.post(f"/campaigns/{campaign.id}/resume")
    assert (unsubmitted.status_code, unsubmitted.json()["code"]) == (409, "changes_not_approved")
    submitted = client.post(
        f"/campaigns/{campaign.id}/pause-review/submit", json={"overall_change_note": "Fix"}
    )
    assert submitted.json() == {"status": "pending_admin_approval"}
    blocked = client.post(f"/campaigns/{campaign.id}/resume")
    assert (blocked.status_code, blocked.json()["code"]) == (409, "approval_pending")

    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    assert admin.post(f"/campaigns/{campaign.id}/approve-changes").json() == {"status": "paused"}

    resumed = client.post(f"/campaigns/{campaign.id}/resume")
    assert (resumed.status_code, resumed.json()["resumed_messages"]) == (200, 3)


def test_resume_never_touches_an_email_that_was_already_sent(
    db_session: Session, app: FastAPI
) -> None:
    """With one email sent before the pause, resume re-plans only the two held ones."""
    campaign, client = _running(db_session, app)
    sent, *_ = _messages(db_session, campaign)
    _mark_sent(db_session, sent, now())
    assert (
        client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"}).json()[
            "held_messages"
        ]
        == 2
    )
    resumed = client.post(f"/campaigns/{campaign.id}/resume")
    assert resumed.json()["resumed_messages"] == 2
    db_session.refresh(sent)
    assert (sent.status, sent.sent_at is not None) == (OutreachMessageStatus.SENT, True)


def test_only_held_emails_can_be_edited(db_session: Session, app: FastAPI) -> None:
    """A sent email answers 409 message_not_editable; the campaign status does not change."""
    campaign, client = _running(db_session, app)
    sent, *_ = _messages(db_session, campaign)
    _mark_sent(db_session, sent, now())
    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{sent.id}",
        json={"subject": SUBJECT, "body": BODY, "change_reason": "Test edit"},
    )
    assert (response.status_code, response.json()["code"]) == (409, "message_not_editable")
    db_session.refresh(campaign)
    assert campaign.status is CampaignStatus.PAUSED


def test_edit_needs_a_paused_campaign(db_session: Session, app: FastAPI) -> None:
    """Editing while the campaign still runs answers 409 campaign_state."""
    campaign, client = _running(db_session, app)
    target = _messages(db_session, campaign)[0]
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}",
        json={"subject": SUBJECT, "body": BODY, "change_reason": "Test edit"},
    )
    assert (response.status_code, response.json()["code"]) == (409, "campaign_state")


def test_an_edit_that_changes_nothing_does_not_trigger_approval(
    db_session: Session, app: FastAPI
) -> None:
    """Saving the unchanged subject and body leaves the campaign paused."""
    campaign, client = _running(db_session, app)
    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    target = _messages(db_session, campaign)[0]
    detail = client.get(f"/campaigns/{campaign.id}/messages/{target.id}").json()
    response = client.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}",
        json={
            "subject": detail["subject"] or "x",
            "body": detail["body"] or "x",
            "change_reason": "Test edit",
        },
    )
    if detail["subject"] and detail["body"]:
        assert response.json() == {"status": "paused", "changed_fields": []}


def test_approve_needs_pending_changes_and_an_admin(db_session: Session, app: FastAPI) -> None:
    """A rep and a manager get 403; an admin with nothing pending gets 409 campaign_state."""
    campaign, owner_client = _running(db_session, app)
    assert owner_client.post(f"/campaigns/{campaign.id}/approve-changes").status_code == 403
    manager = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    assert manager.post(f"/campaigns/{campaign.id}/approve-changes").status_code == 403
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    response = admin.post(f"/campaigns/{campaign.id}/approve-changes")
    assert (response.status_code, response.json()["code"]) == (409, "campaign_state")


def test_manager_cannot_edit_unsent_emails(db_session: Session, app: FastAPI) -> None:
    """A manager is read-only in the monitor: editing answers 403."""
    campaign, client = _running(db_session, app)
    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    target = _messages(db_session, campaign)[0]
    other = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    response = other.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}",
        json={"subject": SUBJECT, "body": BODY, "change_reason": "Test edit"},
    )
    assert response.status_code == 403


def test_admin_can_pause_edit_and_resume_another_reps_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """An admin pauses and edits a rep's campaign (T-337); the edit still needs approval."""
    campaign, _ = _running(db_session, app)
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    assert (
        admin.post(
            f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"}
        ).status_code
        == 200
    )
    target = _messages(db_session, campaign)[0]
    response = admin.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}",
        json={"subject": SUBJECT, "body": BODY, "change_reason": "Test edit"},
    )
    assert response.status_code == 200
    admin.post(f"/campaigns/{campaign.id}/pause-review/submit", json={"overall_change_note": "Fix"})
    assert admin.get(f"/campaigns/{campaign.id}/monitor").json()["status"] == (
        "pending_admin_approval"
    )
    # Resume stays refused until the changes are approved, admin or not (decision kept).
    assert admin.post(f"/campaigns/{campaign.id}/resume").status_code == 409


# --- read routes ------------------------------------------------------------------------------


def test_monitor_counts_filters_and_actions_follow_the_state(
    db_session: Session, app: FastAPI
) -> None:
    """Running: 3 queued and Pause allowed; paused: 3 held, Edit and Resume allowed, and the
    queue tabs split the same rows."""
    campaign, client = _running(db_session, app)
    running = client.get(f"/campaigns/{campaign.id}/monitor").json()
    assert running["status"] == "running"
    assert (running["counts"]["total"], running["counts"]["queued"]) == (3, 3)
    assert running["actions"] == {
        "can_pause": True,
        "can_edit": False,
        "can_approve": False,
        "can_resume": False,
    }

    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    paused = client.get(f"/campaigns/{campaign.id}/monitor").json()
    assert (paused["counts"]["held"], paused["counts"]["queued"]) == (3, 0)
    assert paused["actions"]["can_edit"] and paused["actions"]["can_resume"]
    assert paused["next_send_at"] is None

    queue = client.get(f"/campaigns/{campaign.id}/queue", params={"status": "paused"}).json()
    assert queue["total"] == 3 and all(row["editable"] for row in queue["items"])
    sent_tab = client.get(f"/campaigns/{campaign.id}/queue", params={"status": "sent"}).json()
    assert sent_tab["total"] == 0


def test_admin_sees_the_approve_button_only_while_changes_are_pending(
    db_session: Session, app: FastAPI
) -> None:
    """can_approve is true for an admin only in pending_admin_approval, never for the rep."""
    campaign, client = _running(db_session, app)
    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    target = _messages(db_session, campaign)[0]
    client.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}",
        json={"subject": SUBJECT, "body": BODY, "change_reason": "Test edit"},
    )
    client.post(
        f"/campaigns/{campaign.id}/pause-review/submit", json={"overall_change_note": "Fix"}
    )
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    admin_view = admin.get(f"/campaigns/{campaign.id}/monitor").json()
    # An admin may also keep editing while changes await approval (T-337).
    assert admin_view["actions"] == {
        "can_pause": False,
        "can_edit": True,
        "can_approve": True,
        "can_resume": False,
    }
    rep_view = client.get(f"/campaigns/{campaign.id}/monitor").json()
    assert rep_view["actions"]["can_approve"] is False
    assert rep_view["actions"]["can_resume"] is False


def test_activity_log_lists_start_pause_edit_and_approval_with_actors(
    db_session: Session, app: FastAPI
) -> None:
    """The timeline names who started, paused, edited and approved, newest first, no email text."""
    campaign, client = _running(db_session, app)
    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    target = _messages(db_session, campaign)[0]
    client.patch(
        f"/campaigns/{campaign.id}/messages/{target.id}",
        json={"subject": SUBJECT, "body": BODY, "change_reason": "Test edit"},
    )
    client.post(
        f"/campaigns/{campaign.id}/pause-review/submit", json={"overall_change_note": "Fix"}
    )
    admin_user = make_user(db_session, role=UserRole.ADMIN)
    _client(db_session, app, admin_user).post(f"/campaigns/{campaign.id}/approve-changes")

    items = client.get(f"/campaigns/{campaign.id}/activity").json()["items"]
    # The timeline (T-537) also lists the queued emails; only the recorded control events matter.
    recorded = {
        "admin_approved",
        "admin_approval_requested",
        "email_edited",
        "campaign_paused",
        "campaign_started",
    }
    assert [item["kind"] for item in items if item["kind"] in recorded] == [
        "admin_approved",
        "admin_approval_requested",
        "email_edited",
        "campaign_paused",
        "campaign_started",
    ]
    assert items[0]["actor_email"] == admin_user.email
    assert SUBJECT not in str(items) and BODY not in str(items)


def test_another_rep_cannot_read_the_monitor(db_session: Session, app: FastAPI) -> None:
    """A rep who does not own the campaign gets a fixed 404 on every monitor read."""
    campaign, _ = _running(db_session, app)
    stranger = _client(db_session, app, make_user(db_session))
    for path in ("monitor", "queue", "activity"):
        response = stranger.get(f"/campaigns/{campaign.id}/{path}")
        assert (response.status_code, response.json()["code"]) == (404, "campaign_not_found")
