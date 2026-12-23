"""Backend flow tests of the reply follow-up tail: alert, SLA reminders, mark handled (M6-B8).

Needed because test_m6_flow_backend.py proves a reply reaches the rep's alert and opens its
follow-up clock, and test_notifications_sla.py proves the sweep rules on hand-built rows, but
nothing chained the two to the end: a simulated reply, its alert, the reminders on the next
business day (only the first one emailed), and "Mark handled" through the real HTTP route stopping
them (acceptance criteria 6 and 7). The browser journey stops at "mark handled" on purpose (the
cron cannot be waited for), so this file is where the reminder step is proven.
The real services, the real task bodies and the real route run on PostgreSQL; only the AI
provider, the task queue and the clock are faked. Reuses the helpers of test_m6_flow_backend.py.
Data is synthetic.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from csrf_client import CsrfTestClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_m6_flow_backend import Flow, Pipeline, alerts_of, make_flow, simulate_reply
from test_m6_flow_backend import admin as _admin_fixture
from test_m6_flow_backend import pipeline as _pipeline_fixture

from app.ai.fake_classifier import fake_classifier
from app.config import get_settings
from app.core import clock
from app.core import services as core_services
from app.core.models import User
from app.db import get_session
from app.mail.models import ReplyClassification
from app.main import app as real_app
from app.notifications.models import Notification, NotificationType, SlaReminder
from app.notifications.sla import sla_sweep

# Re-register A8's fixtures under their own names so pytest finds them in this module.
admin = _admin_fixture
pipeline = _pipeline_fixture

# A Wednesday, 15:30 in Kolkata (the default zone, UTC+5:30): inside business hours, so the
# reply is due at that day's close (17:00 local = 11:30 UTC) and reminders begin the next
# business day inside the window (09:00-17:00 local).
REPLY_RECEIVED_AT = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
FIRST_SWEEP_AT = datetime(2026, 12, 17, 5, 0, tzinfo=UTC)  # Thursday 10:30 local, in the window
REMINDER_GAP = timedelta(hours=1)


@pytest.fixture
def at() -> Iterator[object]:
    """Return set(moment) that makes core.clock.now() read `moment`; the shift is removed after."""

    def set_now(moment: datetime) -> None:
        clock.set_offset(moment - clock.real_now())

    yield set_now
    clock.reset_offset()


@pytest.fixture
def app(db_session: Session) -> Iterator[FastAPI]:
    """The real app wired to the test's rolled-back session (as in test_notifications_api)."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    yield real_app
    real_app.dependency_overrides.clear()


def _signed_in(db: Session, app: FastAPI, user: User) -> TestClient:
    """A CSRF-aware client signed in as the user through a real session cookie."""
    client = CsrfTestClient(app)
    token, _ = core_services.create_session(db, user)
    db.commit()
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _reminders_of(db: Session, reply_id: object) -> list[Notification]:
    """Every SLA reminder alert of a reply, oldest first."""
    return list(
        db.scalars(
            select(Notification)
            .where(
                Notification.inbound_message_id == reply_id,
                Notification.type == NotificationType.SLA_REMINDER,
            )
            .order_by(Notification.created_at)
        )
    )


def _clock_of(db: Session, reply_id: object) -> SlaReminder:
    """The one follow-up clock of a reply."""
    return db.scalars(select(SlaReminder).where(SlaReminder.inbound_message_id == reply_id)).one()


def _received_reply(
    db: Session, admin: User, pipeline: Pipeline, at: object
) -> tuple[Flow, object]:
    """Simulate an interested reply on a Wednesday afternoon and run triage and notify."""
    at(REPLY_RECEIVED_AT)  # type: ignore[operator]
    flow = make_flow(db)
    reply_id = simulate_reply(db, admin, flow, "Yes, please send me more details.")
    pipeline.run(reply_id, fake_classifier("interested", 0.95))
    return flow, reply_id


def test_reminders_repeat_hourly_and_stop_when_marked_handled(
    db_session: Session, admin: User, pipeline: Pipeline, at: object, app: FastAPI
) -> None:
    """Alert, then hourly reminders (first one emailed), then the handled route stops them."""
    flow, reply_id = _received_reply(db_session, admin, pipeline, at)

    # The alert exists and the clock is open, but nothing is overdue yet on the reply day.
    assert {alert.user_id for alert in alerts_of(db_session, reply_id)} == {flow.owner.id}
    assert _clock_of(db_session, reply_id).due_at == datetime(2026, 12, 16, 11, 30, tzinfo=UTC)
    at(REPLY_RECEIVED_AT + timedelta(hours=1))  # type: ignore[operator]
    assert sla_sweep(db_session).reminded == 0

    # Next business day, inside the window: the first reminder goes out, and only it is emailed.
    at(FIRST_SWEEP_AT)  # type: ignore[operator]
    first = sla_sweep(db_session)
    assert (first.reminded, first.emailed) == (1, 1)
    # A second sweep in the same minute changes nothing: one reminder per interval.
    assert sla_sweep(db_session).reminded == 0

    # One hour later the second reminder goes out, without an email copy.
    at(FIRST_SWEEP_AT + REMINDER_GAP)  # type: ignore[operator]
    assert sla_sweep(db_session).reminded == 1
    reminders = _reminders_of(db_session, reply_id)
    assert len(reminders) == 2
    assert all(reminder.user_id == flow.owner.id for reminder in reminders)
    assert reminders[0].emailed_at is not None
    assert reminders[1].emailed_at is None

    # The rep marks the reply handled through the real route; the reminders stop for good.
    client = _signed_in(db_session, app, flow.owner)
    response = client.post(f"/replies/{reply_id}/handled", json={"via": "ai"})
    assert response.status_code == 200
    classification = db_session.scalars(
        select(ReplyClassification).where(ReplyClassification.inbound_message_id == reply_id)
    ).one()
    assert classification.handled_at is not None and classification.handled_by == flow.owner.id

    at(FIRST_SWEEP_AT + 2 * REMINDER_GAP)  # type: ignore[operator]
    after = sla_sweep(db_session)
    assert (after.reminded, after.closed) == (0, 1)  # the clock is closed, nothing is sent
    assert len(_reminders_of(db_session, reply_id)) == 2
    assert _clock_of(db_session, reply_id).handled_at is not None


def test_a_reply_handled_before_it_is_due_never_gets_a_reminder(
    db_session: Session, admin: User, pipeline: Pipeline, at: object, app: FastAPI
) -> None:
    """Handled on the reply day: the next day's sweep closes the clock and sends nothing."""
    flow, reply_id = _received_reply(db_session, admin, pipeline, at)

    at(REPLY_RECEIVED_AT + timedelta(minutes=30))  # type: ignore[operator]
    client = _signed_in(db_session, app, flow.owner)
    handled = client.post(f"/replies/{reply_id}/handled", json={"via": "ai"})
    assert handled.status_code == 200

    at(FIRST_SWEEP_AT)  # type: ignore[operator]
    result = sla_sweep(db_session)
    assert (result.reminded, result.emailed) == (0, 0)
    assert _reminders_of(db_session, reply_id) == []
