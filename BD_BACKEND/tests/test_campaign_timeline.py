"""Tests of the campaign activity timeline (T-537): recording, derived rows, paging, access.

Needed because the Activity tab must show the whole history of a campaign (recorded audit
events, per-email rows, replies, bounces and a flagged backfill) without changing any action it
records, and must never show personal data. Runs on real PostgreSQL; users, campaigns, emails and
replies are synthetic; no mail provider or AI model is called.
"""

import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import (
    FakeDraftingEngine,
    make_campaign,
    make_generating_sequence,
    make_reviewable_sequence,
)
from factories.core import make_user
from factories.mail import (
    make_bounce_record,
    make_inbound_message,
    make_mail_thread,
    make_reply_classification,
)
from factories.outreach import make_send_attempt, make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction, record, record_best_effort
from app.campaigns.drafting import run_draft
from app.campaigns.models import Campaign, CampaignLead, CampaignStatus
from app.config import get_settings
from app.core import services
from app.core.clock import now
from app.core.models import User, UserRole
from app.db import get_session
from app.mail.models import ReplyCategory
from app.main import app as real_app
from app.outreach.models import OutreachMessage, OutreachMessageStatus


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _started(db: Session, app: FastAPI) -> tuple[Campaign, TestClient]:
    """A started campaign (three queued emails) and the owner's client."""
    campaign = make_startable_campaign(db)
    client = _client(db, app, db.get(User, campaign.owner_id))
    assert client.post(f"/campaigns/{campaign.id}/start").status_code == 200
    return campaign, client


def _timeline(client: TestClient, campaign: Campaign, **params: object) -> dict:
    """The activity response for the campaign (asserting it answered 200)."""
    response = client.get(f"/campaigns/{campaign.id}/activity", params=params)
    assert response.status_code == 200
    return response.json()


def _kinds(body: dict) -> list[str]:
    return [item["kind"] for item in body["items"]]


# --- recording never changes the action -----------------------------------------------------


def test_best_effort_record_swallows_a_failed_write(db_session: Session) -> None:
    """A forbidden summary key makes the audit write fail: None is returned, nothing is raised."""
    campaign = make_campaign(db_session)
    kept = record(db_session, action=AuditAction.CAMPAIGN_CREATED, object_id=str(campaign.id))

    result = record_best_effort(
        db_session,
        action=AuditAction.CAMPAIGN_COMPLETED,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"password": "never stored"},
    )

    assert result is None
    # The caller's earlier row survives: only the failed write is rolled back.
    assert db_session.get(AuditLog, kept.id) is not None
    assert (
        db_session.scalar(
            select(AuditLog).where(AuditLog.action == AuditAction.CAMPAIGN_COMPLETED.value)
        )
        is None
    )


def test_best_effort_record_writes_one_row_on_success(db_session: Session) -> None:
    """A valid event is stored once with the campaign id as the object."""
    campaign = make_campaign(db_session)

    row = record_best_effort(
        db_session,
        action=AuditAction.CAMPAIGN_COMPLETED,
        object_type="campaign",
        object_id=str(campaign.id),
    )

    assert row is not None and row.object_id == str(campaign.id)


def test_drafting_records_lead_and_finish_events_without_changing_the_result(
    db_session: Session,
) -> None:
    """run_draft still returns Ready and finalizes the campaign; two events are recorded."""
    sequence = make_generating_sequence(db_session)
    lead = db_session.get(CampaignLead, sequence.campaign_lead_id)

    run_draft(db_session, sequence.id, FakeDraftingEngine())

    rows = {
        row.action: row
        for row in db_session.scalars(
            select(AuditLog).where(AuditLog.object_id == str(lead.campaign_id))
        )
    }
    drafted = rows[AuditAction.CAMPAIGN_SEQUENCE_DRAFTED.value]
    assert drafted.object_type == "campaign"
    assert drafted.summary["person_id"] == str(lead.person_id)
    assert drafted.summary["status"] == "ready"
    assert drafted.summary["failed_checks"] == 0
    assert AuditAction.CAMPAIGN_DRAFTING_FINISHED.value in rows
    campaign = db_session.get(Campaign, lead.campaign_id)
    assert campaign.status is CampaignStatus.AWAITING_REVIEW


def test_start_records_one_event_and_the_queue_is_unchanged(
    db_session: Session, app: FastAPI
) -> None:
    """Starting still queues three emails and writes exactly one campaign.started row."""
    campaign, _ = _started(db_session, app)

    started = db_session.scalars(
        select(AuditLog).where(
            AuditLog.object_id == str(campaign.id),
            AuditLog.action == AuditAction.CAMPAIGN_STARTED.value,
        )
    ).all()
    queued = db_session.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    ).all()
    assert len(started) == 1 and len(queued) == 3


# --- the endpoint -----------------------------------------------------------------------------


def test_timeline_lists_started_and_queued_emails_newest_first(
    db_session: Session, app: FastAPI
) -> None:
    """A started campaign shows the start, three queued emails and a backfilled creation row."""
    campaign, client = _started(db_session, app)

    body = _timeline(client, campaign)

    kinds = _kinds(body)
    assert kinds.count("email_queued") == 3
    assert "campaign_started" in kinds
    times = [item["at"] for item in body["items"]]
    assert times == sorted(times, reverse=True)
    assert body["total"] == len(body["items"])
    # Rows keep the earlier activity-log fields so existing readers still work.
    first = body["items"][0]
    assert first["action"] == first["kind"] and first["detail"] == first["title"]


def test_timeline_pages_without_gaps_or_repeats(db_session: Session, app: FastAPI) -> None:
    """Two pages of two rows together equal the first four rows of the full list."""
    campaign, client = _started(db_session, app)

    full = _timeline(client, campaign, limit=200)
    first = _timeline(client, campaign, limit=2, offset=0)
    second = _timeline(client, campaign, limit=2, offset=2)

    ids = [item["id"] for item in full["items"]]
    assert [item["id"] for item in first["items"] + second["items"]] == ids[:4]
    assert first["has_more"] is True and first["total"] == full["total"]


def test_group_filter_returns_only_that_tab(db_session: Session, app: FastAPI) -> None:
    """The sending tab holds the start and queued emails; setup and replies do not."""
    campaign, client = _started(db_session, app)

    sending = _timeline(client, campaign, group="sending")
    replies = _timeline(client, campaign, group="replies")

    assert {item["group"] for item in sending["items"]} == {"sending"}
    assert "campaign_started" in _kinds(sending)
    assert replies["items"] == [] and replies["total"] == 0


def test_sent_failed_and_retried_emails_are_derived_from_the_queue(
    db_session: Session, app: FastAPI
) -> None:
    """A sent row, a failed-for-good row and a retried attempt each give one timeline row."""
    campaign, client = _started(db_session, app)
    first, second, third = db_session.scalars(
        select(OutreachMessage)
        .where(OutreachMessage.campaign_id == campaign.id)
        .order_by(OutreachMessage.planned_for, OutreachMessage.id)
    ).all()
    # A sent row always has a slot and a send time (ck_outreach_messages_scheduled_has_slot and
    # ck_outreach_messages_sent_has_time); a failed row has used at least one attempt.
    first.status, first.scheduled_for, first.sent_at = (
        OutreachMessageStatus.SENT,
        now(),
        now(),
    )
    second.status, second.attempts = OutreachMessageStatus.FAILED, 2
    make_send_attempt(db_session, message=second, attempt_number=1, error_class="throttled")
    make_send_attempt(db_session, message=second, attempt_number=2, error_class="throttled")
    db_session.flush()

    kinds = _kinds(_timeline(client, campaign, limit=200))

    assert kinds.count("email_sent") == 1
    assert kinds.count("email_failed") == 1
    assert kinds.count("email_retried") == 1  # attempt 2 is the final failure, shown as failed
    assert third.status is not OutreachMessageStatus.SENT


def test_reply_unsubscribe_and_bounce_events_are_derived(
    db_session: Session, app: FastAPI
) -> None:
    """A classified reply, an unsubscribe and a bounce appear on the replies tab."""
    campaign, client = _started(db_session, app)
    message = db_session.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    ).first()
    thread = make_mail_thread(db_session, campaign=campaign)
    interested = make_inbound_message(db_session, thread=thread)
    make_reply_classification(db_session, inbound=interested)
    leaving = make_inbound_message(db_session, thread=thread, received_at=now() + timedelta(1))
    make_reply_classification(db_session, inbound=leaving, category=ReplyCategory.UNSUBSCRIBE)
    make_bounce_record(db_session, outreach_message_id=message.id)

    body = _timeline(client, campaign, group="replies")

    assert sorted(_kinds(body)) == ["bounced", "reply_received", "unsubscribed"]


def test_details_and_titles_hold_no_personal_data(db_session: Session, app: FastAPI) -> None:
    """No address, name or email text appears in any row of a busy campaign."""
    campaign, client = _started(db_session, app)
    message = db_session.scalars(
        select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id)
    ).first()
    thread = make_mail_thread(db_session, campaign=campaign)
    inbound = make_inbound_message(
        db_session, thread=thread, body_text="private reply text", subject="private subject"
    )
    make_reply_classification(db_session, inbound=inbound)
    make_bounce_record(db_session, outreach_message_id=message.id)

    text = str(_timeline(client, campaign, limit=200)["items"])

    for forbidden in ("@acme.example", "private reply text", "private subject", "<p>"):
        assert forbidden not in text


def test_reviewer_feedback_text_is_shown_on_the_approvals_tab(
    db_session: Session, app: FastAPI
) -> None:
    """A changes_requested row carries the reviewer's feedback text; an approval row is listed."""
    campaign = make_campaign(db_session, status=CampaignStatus.AWAITING_REVIEW)
    sequence = make_reviewable_sequence(db_session, campaign=campaign)
    record(
        db_session,
        action=AuditAction.SEQUENCE_CHANGES_REQUESTED,
        object_type="email_sequence",
        object_id=str(sequence.id),
        summary={"feedback_length": 10, "feedback": "Too salesy"},
    )
    record(
        db_session,
        action=AuditAction.CAMPAIGN_DRAFTS_APPROVED,
        object_type="campaign",
        object_id=str(campaign.id),
    )
    client = _client(db_session, app, db_session.get(User, campaign.owner_id))

    body = _timeline(client, campaign, group="approvals", limit=200)

    feedback = [item for item in body["items"] if item["kind"] == "changes_requested"]
    assert feedback[0]["details"]["feedback"] == "Too salesy"
    assert "campaign_approved" in _kinds(body)
    approved = [item for item in body["items"] if item["kind"] == "campaign_approved"]
    assert not any(item["backfilled"] for item in approved)


def test_backfilled_campaign_returns_created_drafts_and_approval(
    db_session: Session, app: FastAPI
) -> None:
    """No audit rows: created, drafts and approval still show, flagged backfilled."""
    campaign = make_campaign(db_session, status=CampaignStatus.AWAITING_REVIEW)
    make_reviewable_sequence(db_session, campaign=campaign)
    client = _client(db_session, app, db_session.get(User, campaign.owner_id))

    body = _timeline(client, campaign, limit=200)

    backfilled = {item["kind"] for item in body["items"] if item["backfilled"]}
    wanted = {"campaign_created", "drafting_started", "lead_drafted", "campaign_approved"}
    assert wanted <= backfilled
    assert all(item["actor_name"] is None for item in body["items"])


# --- permissions ------------------------------------------------------------------------------


def test_another_rep_gets_404_and_anonymous_is_refused(db_session: Session, app: FastAPI) -> None:
    """Another rep's campaign answers the fixed 404; no cookie answers 401."""
    campaign, _ = _started(db_session, app)
    stranger = _client(db_session, app, make_user(db_session))

    response = stranger.get(f"/campaigns/{campaign.id}/activity")

    assert (response.status_code, response.json()["code"]) == (404, "campaign_not_found")
    assert CsrfTestClient(app).get(f"/campaigns/{campaign.id}/activity").status_code == 401
    assert stranger.get(f"/campaigns/{uuid.uuid4()}/activity").status_code == 404


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_manager_and_admin_can_read_any_campaign(
    db_session: Session, app: FastAPI, role: UserRole
) -> None:
    """Manager and admin read the timeline of a rep's campaign (read-only route)."""
    campaign, _ = _started(db_session, app)
    reader = _client(db_session, app, make_user(db_session, role=role))

    assert reader.get(f"/campaigns/{campaign.id}/activity").status_code == 200
    assert reader.post(f"/campaigns/{campaign.id}/activity").status_code in (403, 405)
