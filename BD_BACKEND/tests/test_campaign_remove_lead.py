"""Tests of "Remove lead from campaign" in the monitor's inspect view (T-341).

Needed because removing a lead must clean every related row in one transaction (campaign lead,
sequence, drafts, queue rows), keep the counters honest, leave cooling-off history alone, refuse a
lead that was already emailed, and be audited. Synthetic data; real PostgreSQL, no real sending.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.leads import make_touch
from factories.outreach import make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EmailDraft,
    EmailSequence,
)
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import Person, Touch
from app.main import app as real_app
from app.outreach.models import OutreachMessage, OutreachMessageStatus


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(db: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _started(db: Session, app: FastAPI, *, leads: int = 2, pause: bool = True):
    """A started campaign (optionally paused) with `leads` leads and the owner's client."""
    campaign = make_startable_campaign(db, leads=leads)
    client = _client(db, app, db.get(User, campaign.owner_id))
    client.post(f"/campaigns/{campaign.id}/start")
    if pause:
        client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    return campaign, client


def _count(db: Session, model) -> int:
    """Row count of a model's table."""
    return db.scalar(select(func.count()).select_from(model)) or 0


def _first_message(db: Session, campaign: Campaign) -> OutreachMessage:
    """The first queue row of the campaign (any lead)."""
    return db.scalars(
        select(OutreachMessage)
        .where(OutreachMessage.campaign_id == campaign.id)
        .order_by(OutreachMessage.created_at, OutreachMessage.id)
    ).first()


def _remove(client: TestClient, campaign: Campaign, message: OutreachMessage):
    """Call the remove-lead route for the lead of this queue row."""
    return client.post(
        f"/campaigns/{campaign.id}/messages/{message.id}/remove-lead",
        json={"change_reason": "Test removal"},
    )


def test_removing_a_lead_deletes_every_related_row_and_updates_the_counts(
    db_session: Session, app: FastAPI
) -> None:
    """Two leads, one removed: its lead row, sequence, drafts and 3 queue rows are gone."""
    campaign, client = _started(db_session, app)
    assert _count(db_session, OutreachMessage) == 6
    message = _first_message(db_session, campaign)

    response = _remove(client, campaign, message)

    assert response.status_code == 200
    assert response.json() == {"status": "paused", "removed_messages": 3}
    assert _count(db_session, CampaignLead) == 1
    assert _count(db_session, EmailSequence) == 1
    assert _count(db_session, EmailDraft) == 3
    assert _count(db_session, OutreachMessage) == 3
    # Monitor and Campaign Details read the same tables, so their counters follow.
    monitor = client.get(f"/campaigns/{campaign.id}/monitor").json()
    assert monitor["counts"]["total"] == 3
    detail = client.get(f"/campaigns/{campaign.id}").json()
    assert (detail["lead_count"], detail["eligible_count"]) == (1, 1)


def test_removal_is_audited_with_who_which_campaign_and_when(
    db_session: Session, app: FastAPI
) -> None:
    """One audit row: the actor, the campaign id, a timestamp, counts and the person id only."""
    campaign, client = _started(db_session, app)
    message = _first_message(db_session, campaign)
    person_id = db_session.scalar(
        select(CampaignLead.person_id)
        .join(EmailSequence, EmailSequence.campaign_lead_id == CampaignLead.id)
        .join(EmailDraft, EmailDraft.sequence_id == EmailSequence.id)
        .where(EmailDraft.id == message.draft_id)
    )
    _remove(client, campaign, message)
    rows = list(
        db_session.scalars(select(AuditLog).where(AuditLog.action == "campaign.lead_removed"))
    )
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_user_id == campaign.owner_id
    assert row.object_id == str(campaign.id)
    assert row.occurred_at is not None
    assert row.summary == {"person_id": str(person_id), "removed_messages": 3}
    # The activity log on the monitor shows it.
    activity = client.get(f"/campaigns/{campaign.id}/activity").json()["items"]
    assert any(item["action"] == "campaign.lead_removed" for item in activity)


def test_removal_leaves_the_leads_earlier_contact_history_alone(
    db_session: Session, app: FastAPI
) -> None:
    """A prior campaign's touch and last_contacted_at are not changed (cooling-off is kept)."""
    campaign, client = _started(db_session, app)
    message = _first_message(db_session, campaign)
    person = db_session.scalar(
        select(Person)
        .join(CampaignLead, CampaignLead.person_id == Person.id)
        .join(EmailSequence, EmailSequence.campaign_lead_id == CampaignLead.id)
        .join(EmailDraft, EmailDraft.sequence_id == EmailSequence.id)
        .where(EmailDraft.id == message.draft_id)
    )
    earlier = now()
    person.last_contacted_at = earlier
    touch = make_touch(db_session, person=person, occurred_at=earlier)
    db_session.flush()

    assert _remove(client, campaign, message).status_code == 200

    db_session.refresh(person)
    assert person.last_contacted_at == earlier
    assert db_session.get(Touch, touch.id) is not None


@pytest.mark.parametrize("status", [OutreachMessageStatus.SENT, OutreachMessageStatus.SENDING])
def test_a_lead_with_a_dispatched_email_cannot_be_removed(
    db_session: Session, app: FastAPI, status: OutreachMessageStatus
) -> None:
    """Any step sent or being sent: 409 lead_already_contacted and nothing is deleted."""
    campaign, client = _started(db_session, app)
    message = _first_message(db_session, campaign)
    message.status = status
    message.scheduled_for = now()
    if status is OutreachMessageStatus.SENT:
        message.sent_at = now()
    else:
        # The database requires a worker name and claim time together on a `sending` row.
        message.claimed_by = "test-worker"
        message.claimed_at = now()
    db_session.flush()

    response = _remove(client, campaign, message)

    assert response.status_code == 409
    assert response.json()["code"] == "lead_already_contacted"
    assert _count(db_session, CampaignLead) == 2
    assert _count(db_session, OutreachMessage) == 6
    assert not list(
        db_session.scalars(select(AuditLog).where(AuditLog.action == "campaign.lead_removed"))
    )


def test_a_later_step_already_sent_also_blocks_removal(db_session: Session, app: FastAPI) -> None:
    """The check covers the whole sequence: a sent follow-up blocks even from the first email."""
    campaign, client = _started(db_session, app, leads=1)
    messages = list(
        db_session.scalars(
            select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
        )
    )
    messages[1].status = OutreachMessageStatus.SENT
    messages[1].scheduled_for = messages[1].sent_at = now()
    db_session.flush()
    assert _remove(client, campaign, messages[0]).status_code == 409


def test_removing_the_last_lead_of_a_paused_campaign_completes_it(
    db_session: Session, app: FastAPI
) -> None:
    """Nothing left to send or resume: the paused campaign becomes completed."""
    campaign, client = _started(db_session, app, leads=1)
    response = _remove(client, campaign, _first_message(db_session, campaign))
    assert response.status_code == 200
    assert response.json()["status"] == CampaignStatus.COMPLETED.value


def test_a_running_campaign_refuses_removal_and_hides_the_button(
    db_session: Session, app: FastAPI
) -> None:
    """Removal needs a pause first: 409 campaign_state, and inspect offers no remove action."""
    campaign, client = _started(db_session, app, pause=False)
    message = _first_message(db_session, campaign)
    response = _remove(client, campaign, message)
    assert (response.status_code, response.json()["code"]) == (409, "campaign_state")
    view = client.get(f"/campaigns/{campaign.id}/messages/{message.id}/inspect").json()
    assert (view["can_remove"], view["remove_block_reason"]) == (False, None)
    assert _count(db_session, CampaignLead) == 2


def test_inspect_tells_the_screen_whether_removal_is_possible(
    db_session: Session, app: FastAPI
) -> None:
    """Owner: can_remove true, then false with a reason once an email was sent; manager: hidden."""
    campaign, client = _started(db_session, app)
    message = _first_message(db_session, campaign)
    url = f"/campaigns/{campaign.id}/messages/{message.id}/inspect"
    view = client.get(url).json()
    assert (view["can_remove"], view["remove_block_reason"]) == (True, None)

    manager = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    seen = manager.get(url).json()
    assert (seen["can_remove"], seen["remove_block_reason"]) == (False, None)

    message.status = OutreachMessageStatus.SENT
    message.scheduled_for = message.sent_at = now()
    db_session.flush()
    blocked = client.get(url).json()
    assert blocked["can_remove"] is False
    assert "already sent" in blocked["remove_block_reason"]


def test_only_the_owner_or_an_admin_may_remove_a_lead(db_session: Session, app: FastAPI) -> None:
    """Manager 403, another rep 404, admin allowed; an unknown email is 404."""
    campaign, owner_client = _started(db_session, app, leads=3)
    messages = list(
        db_session.scalars(
            select(OutreachMessage)
            .where(OutreachMessage.campaign_id == campaign.id)
            .order_by(OutreachMessage.created_at, OutreachMessage.id)
        )
    )
    manager = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    other_rep = _client(db_session, app, make_user(db_session))
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))
    assert _remove(manager, campaign, messages[0]).status_code == 403
    assert _remove(other_rep, campaign, messages[0]).status_code == 404
    assert (
        owner_client.post(
            f"/campaigns/{campaign.id}/messages/00000000-0000-0000-0000-000000000000/remove-lead",
            json={"change_reason": "Test removal"},
        ).status_code
        == 404
    )
    assert _remove(admin, campaign, messages[0]).status_code == 200


def test_a_completed_campaign_refuses_removal(db_session: Session, app: FastAPI) -> None:
    """Outside running, paused or waiting-for-approval the answer is 409 campaign_state."""
    campaign, client = _started(db_session, app)
    message = _first_message(db_session, campaign)
    campaign.status = CampaignStatus.COMPLETED
    db_session.flush()
    response = _remove(client, campaign, message)
    assert response.status_code == 409
    assert response.json()["code"] == "campaign_state"
