"""Tests for submit, retry and the per-lead list, and for the draft job's queueing (M4-B3).

Needed because submitting a campaign must create exactly one sequence per eligible lead before
any job is queued, a retry must never duplicate work, the lead list must show drafting progress
without contact details, and the job queue must refuse a second waiting job for the same
sequence. Uses a recording queue for the API tests and Procrastinate's in-memory connector for
the queue tests; never a real job queue or Gemini. All data is synthetic.
"""

import asyncio
import uuid
from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import (
    RecordingSequenceQueue,
    make_campaign,
    make_campaign_lead,
    make_generating_sequence,
)
from factories.core import make_user
from factories.leads import make_company, make_person, make_person_email
from fastapi import FastAPI
from fastapi.testclient import TestClient
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.campaigns import tasks
from app.campaigns.api import get_sequence_queue
from app.campaigns.models import (
    CampaignStatus,
    EligibilityResult,
    EmailDraft,
    EmailSequence,
    SequenceStatus,
)
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.worker import app as worker_app

CAMPAIGNS_URL = "/campaigns"


@pytest.fixture
def queue() -> RecordingSequenceQueue:
    """The recording stand-in for the job queue, shared by the API under test."""
    return RecordingSequenceQueue()


@pytest.fixture
def app(db_session: Session, queue: RecordingSequenceQueue) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session and the recording queue."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_sequence_queue] = lambda: queue
    yield real_app
    real_app.dependency_overrides.clear()


def _client(session: Session, app: FastAPI, user: User) -> TestClient:
    """A client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = services.create_session(session, user)
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _draft_campaign(session: Session, owner: User, *, eligible: int, excluded: int = 0) -> str:
    """A draft campaign with the given number of eligible and excluded leads; returns its id."""
    campaign = make_campaign(session, owner=owner)
    for _ in range(eligible):
        person = make_person(session, company_id=make_company(session).id)
        make_person_email(session, person=person)
        make_campaign_lead(session, campaign=campaign, person=person)
    for _ in range(excluded):
        make_campaign_lead(
            session,
            campaign=campaign,
            eligibility_result=EligibilityResult.EXCLUDED,
            exclusion_reason="opted_out",
        )
    session.commit()
    return str(campaign.id)


def _sequence_count(session: Session) -> int:
    """How many sequences exist in total."""
    return session.scalar(select(func.count()).select_from(EmailSequence)) or 0


def test_submit_creates_one_sequence_per_eligible_lead_and_queues_them(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """Three eligible and two excluded leads: three sequences, three jobs, campaign Generating."""
    rep = make_user(db_session)
    campaign_id = _draft_campaign(db_session, rep, eligible=3, excluded=2)

    response = _client(db_session, app, rep).post(f"{CAMPAIGNS_URL}/{campaign_id}/submit")

    assert response.status_code == 200
    assert response.json()["status"] == CampaignStatus.GENERATING.value
    sequences = db_session.scalars(select(EmailSequence)).all()
    assert len(sequences) == 3
    assert {sequence.status for sequence in sequences} == {SequenceStatus.GENERATING}
    assert sorted(queue.queued) == sorted(sequence.id for sequence in sequences)


def test_submit_records_one_drafting_started_event_for_the_campaign(
    db_session: Session, app: FastAPI
) -> None:
    """Submit writes one campaign.submitted audit row (T-537) with the campaign id as object."""
    rep = make_user(db_session)
    campaign_id = _draft_campaign(db_session, rep, eligible=2)

    response = _client(db_session, app, rep).post(f"{CAMPAIGNS_URL}/{campaign_id}/submit")

    assert response.status_code == 200
    rows = db_session.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.CAMPAIGN_SUBMITTED.value)
    ).all()
    assert [(row.object_type, row.object_id, row.actor_user_id) for row in rows] == [
        ("campaign", str(campaign_id), rep.id)
    ]
    assert rows[0].summary == {"eligible_count": 2, "sequences": 2}


def test_second_submit_adds_no_sequences_and_queues_nothing(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """A repeated submit answers 409 and leaves the sequences and the queue untouched."""
    rep = make_user(db_session)
    client = _client(db_session, app, rep)
    campaign_id = _draft_campaign(db_session, rep, eligible=2)
    client.post(f"{CAMPAIGNS_URL}/{campaign_id}/submit")

    second = client.post(f"{CAMPAIGNS_URL}/{campaign_id}/submit")

    assert second.status_code == 409
    assert _sequence_count(db_session) == 2
    assert len(queue.queued) == 2


def test_retry_requeues_only_sequences_still_generating(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """After an outage the owner re-queues the stuck sequences; a finished one is left alone."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.GENERATING)
    stuck = make_generating_sequence(db_session, campaign=campaign)
    done = make_generating_sequence(db_session, campaign=campaign)
    done.status = SequenceStatus.READY
    db_session.commit()

    response = _client(db_session, app, rep).post(f"{CAMPAIGNS_URL}/{campaign.id}/retry")

    assert response.status_code == 200
    assert queue.queued == [stuck.id]
    assert done.id not in queue.queued


def test_retry_needs_a_generating_campaign(db_session: Session, app: FastAPI) -> None:
    """Retrying a draft (or any campaign that is not generating) answers 409."""
    rep = make_user(db_session)
    campaign_id = _draft_campaign(db_session, rep, eligible=1)

    response = _client(db_session, app, rep).post(f"{CAMPAIGNS_URL}/{campaign_id}/retry")

    assert response.status_code == 409


def test_retry_is_owner_only(db_session: Session, app: FastAPI) -> None:
    """Another rep gets 404; a manager or admin, who can see it, gets 403 (read-only)."""
    campaign = make_campaign(db_session, status=CampaignStatus.GENERATING)

    other_rep = _client(db_session, app, make_user(db_session))
    manager = _client(db_session, app, make_user(db_session, role=UserRole.MANAGER))
    admin = _client(db_session, app, make_user(db_session, role=UserRole.ADMIN))

    assert other_rep.post(f"{CAMPAIGNS_URL}/{campaign.id}/retry").status_code == 404
    assert manager.post(f"{CAMPAIGNS_URL}/{campaign.id}/retry").status_code == 403
    assert admin.post(f"{CAMPAIGNS_URL}/{campaign.id}/retry").status_code == 403


def test_lead_list_shows_progress_without_contact_details(
    db_session: Session, app: FastAPI
) -> None:
    """Eligible leads show their sequence status, excluded ones their reason; no email appears."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.GENERATING)
    sequence = make_generating_sequence(db_session, campaign=campaign)
    make_campaign_lead(
        db_session,
        campaign=campaign,
        eligibility_result=EligibilityResult.EXCLUDED,
        exclusion_reason="opted_out",
    )
    db_session.commit()

    response = _client(db_session, app, rep).get(f"{CAMPAIGNS_URL}/{campaign.id}/leads")

    body = response.json()
    assert response.status_code == 200
    assert body["total"] == 2
    by_status = {item["sequence_status"]: item for item in body["items"]}
    assert by_status["generating"]["sequence_id"] == str(sequence.id)
    assert by_status[None]["exclusion_reason"] == "opted_out"
    assert by_status[None]["sequence_id"] is None
    assert "@" not in response.text


def test_lead_list_pages(db_session: Session, app: FastAPI) -> None:
    """limit and offset page the list while total stays the full count."""
    rep = make_user(db_session)
    campaign_id = _draft_campaign(db_session, rep, eligible=3)

    page = _client(db_session, app, rep).get(
        f"{CAMPAIGNS_URL}/{campaign_id}/leads", params={"limit": 2, "offset": 2}
    )

    assert page.json()["total"] == 3
    assert len(page.json()["items"]) == 1


def test_lead_list_visibility(db_session: Session, app: FastAPI) -> None:
    """The owner and any manager or admin may read it; another rep gets 404."""
    campaign = make_campaign(db_session)

    assert (
        _client(db_session, app, make_user(db_session))
        .get(f"{CAMPAIGNS_URL}/{campaign.id}/leads")
        .status_code
        == 404
    )
    for role in (UserRole.MANAGER, UserRole.ADMIN):
        client = _client(db_session, app, make_user(db_session, role=role))
        assert client.get(f"{CAMPAIGNS_URL}/{campaign.id}/leads").status_code == 200


def test_queueing_lock_refuses_a_second_waiting_job_for_one_sequence() -> None:
    """Queueing the same sequence twice while its job waits queues it once."""
    sequence_id = uuid.uuid4()
    connector = InMemoryConnector()
    with worker_app.replace_connector(connector):
        first = asyncio.run(tasks.defer_draft_sequences([sequence_id]))
        second = asyncio.run(tasks.defer_draft_sequences([sequence_id]))

    assert (first, second) == (1, 0)
    assert len(connector.jobs) == 1


def test_one_job_is_queued_per_sequence() -> None:
    """Three different sequences make three jobs with their own queueing locks."""
    ids = [uuid.uuid4() for _ in range(3)]
    connector = InMemoryConnector()
    with worker_app.replace_connector(connector):
        queued = asyncio.run(tasks.defer_draft_sequences(ids))

    assert queued == 3
    locks = {job["queueing_lock"] for job in connector.jobs.values()}
    assert locks == {tasks.queueing_lock_for(sequence_id) for sequence_id in ids}


def test_task_is_registered_and_retries_only_provider_outages() -> None:
    """The task is known to the worker and its retry strategy covers AiUnavailableError only."""
    from app.ai.adapter import AiUnavailableError

    assert tasks.DRAFT_SEQUENCE_TASK_NAME in worker_app.tasks
    assert tasks.DRAFT_RETRY.retry_exceptions == {AiUnavailableError}
    assert tasks.DRAFT_RETRY.max_attempts == 5


def test_submit_only_queues_it_does_not_draft_in_the_request(
    db_session: Session, app: FastAPI, queue: RecordingSequenceQueue
) -> None:
    """Submitting stores no draft: drafting happens later in the worker."""
    rep = make_user(db_session)
    campaign_id = _draft_campaign(db_session, rep, eligible=1)

    _client(db_session, app, rep).post(f"{CAMPAIGNS_URL}/{campaign_id}/submit")

    assert db_session.scalar(select(func.count()).select_from(EmailDraft)) == 0
    assert len(queue.queued) == 1
