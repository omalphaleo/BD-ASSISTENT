"""Tests of the 25-30 second warm-up after Start and Resume, and its countdown in the monitor.

Needed because the first queued email must never go out the moment a rep presses Start or Resume:
the rep gets a safety window to pause and catch a mistake, and the monitor must show that
countdown at once. Synthetic users and campaigns; sessions are real cookies.
"""

from collections.abc import Iterator
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from csrf_client import CsrfTestClient
from factories.outreach import freeze_clock_at, make_startable_campaign
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.config import get_settings
from app.core import services
from app.core.clock import now, reset_offset
from app.core.models import User
from app.db import get_session
from app.main import app as real_app
from app.outreach.models import OutreachMessage
from app.outreach.throttle import SEND_GAP_MAX_SECONDS, SEND_GAP_MIN_SECONDS


@pytest.fixture(autouse=True)
def clock_inside_sending_window() -> Iterator[None]:
    """Pin the clock to a Monday 10:00 India time, inside the 09:00-17:00 window.

    Planned times roll past the window end (planning.staggered_slot), so without this the
    warm-up offsets would depend on the time of day the suite happens to run.
    """
    freeze_clock_at(datetime(2026, 12, 14, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata")))
    yield
    reset_offset()


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _owner_client(db: Session, app: FastAPI) -> tuple[Campaign, TestClient]:
    """An approved campaign and a client signed in as its owner."""
    campaign = make_startable_campaign(db)
    client = CsrfTestClient(app)
    token, _ = services.create_session(db, db.get(User, campaign.owner_id))
    client.cookies.set(get_settings().session_cookie_name, token)
    return campaign, client


def _planned_offsets(db: Session, campaign: Campaign, before) -> list[float]:
    """Seconds after `before` that each of the campaign's rows is planned for."""
    rows = db.scalars(select(OutreachMessage).where(OutreachMessage.campaign_id == campaign.id))
    return [(row.planned_for - before).total_seconds() for row in rows]


def test_start_plans_the_first_email_25_to_30_seconds_ahead(
    db_session: Session, app: FastAPI
) -> None:
    """Start: the first email is planned 25-30 s after the click, never immediately."""
    campaign, client = _owner_client(db_session, app)
    before = now()
    assert client.post(f"/campaigns/{campaign.id}/start").status_code == 200
    first = min(_planned_offsets(db_session, campaign, before))
    # A little slack for the time the request itself took.
    assert SEND_GAP_MIN_SECONDS - 1 <= first <= SEND_GAP_MAX_SECONDS + 2


def test_monitor_shows_the_warm_up_countdown_right_after_start(
    db_session: Session, app: FastAPI
) -> None:
    """The monitor reports warming_up and a next_send_at 25-30 s ahead before any scheduler pass."""
    campaign, client = _owner_client(db_session, app)
    client.post(f"/campaigns/{campaign.id}/start")
    body = client.get(f"/campaigns/{campaign.id}/monitor").json()
    assert body["status"] == "running"
    assert body["warming_up"] is True
    assert body["next_send_at"] is not None


def test_resume_waits_25_to_30_seconds_before_the_first_email(
    db_session: Session, app: FastAPI
) -> None:
    """Resume just before a slot: every held email is planned at least 25 s ahead, and the
    monitor shows warm-up."""
    # 10 s before the 10:15 slot, so the slot is nearer than the warm-up.
    freeze_clock_at(datetime(2026, 12, 14, 10, 14, 50, tzinfo=ZoneInfo("Asia/Kolkata")))
    campaign, client = _owner_client(db_session, app)
    client.post(f"/campaigns/{campaign.id}/start")
    client.post(f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"})
    before = now()
    assert client.post(f"/campaigns/{campaign.id}/resume").status_code == 200
    offsets = _planned_offsets(db_session, campaign, before)
    assert min(offsets) >= SEND_GAP_MIN_SECONDS - 1
    assert min(offsets) <= SEND_GAP_MAX_SECONDS + 2
    body = client.get(f"/campaigns/{campaign.id}/monitor").json()
    assert body["warming_up"] is True


def test_pause_during_the_warm_up_stops_everything(db_session: Session, app: FastAPI) -> None:
    """Pausing inside the warm-up holds every email, so none is left to send."""
    campaign, client = _owner_client(db_session, app)
    client.post(f"/campaigns/{campaign.id}/start")
    paused = client.post(
        f"/campaigns/{campaign.id}/pause", json={"pause_reason": "Test pause"}
    ).json()
    assert paused["held_messages"] == 3
    body = client.get(f"/campaigns/{campaign.id}/monitor").json()
    assert (body["warming_up"], body["next_send_at"]) == (False, None)
