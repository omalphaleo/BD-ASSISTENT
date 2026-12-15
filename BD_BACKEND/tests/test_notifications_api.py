"""Tests of the /notifications routes and notify() on a real PostgreSQL (M5-A10).

Needed because every role may open the dashboard (own figures or team totals, D-102) and the
bell must list, count and clear only the signed-in user's own alerts: another user's alert is a
plain 404, marking read is idempotent, and notify_failed_send keeps its A7 behaviour on top of
the generic notify(). Users sign in through a real session cookie; data is synthetic.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.core import make_user
from factories.mail import make_planned_messages
from factories.notifications import make_notification
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import services as core_services
from app.core.models import User, UserRole
from app.db import get_session
from app.main import app as real_app
from app.notifications import services
from app.notifications.models import Notification, NotificationType
from app.outreach.models import OutreachMessageStatus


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
        token, _ = core_services.create_session(session, user)
        client.cookies.set(get_settings().session_cookie_name, token)
    return client


def test_every_route_requires_a_session(db_session: Session, app: FastAPI) -> None:
    """An anonymous read of the dashboard or the list is refused (anonymous POSTs fail CSRF)."""
    client = _client(db_session, app, None)
    assert client.get("/notifications/dashboard").status_code == 401
    assert client.get("/notifications").status_code == 401


@pytest.mark.parametrize("role", list(UserRole))
def test_every_role_can_open_the_dashboard(
    db_session: Session, app: FastAPI, role: UserRole
) -> None:
    """Rep, manager and admin all get the figures; only the scope differs."""
    user = make_user(db_session, role=role)

    response = _client(db_session, app, user).get("/notifications/dashboard")

    assert response.status_code == 200
    body = response.json()
    assert body["scope"] == ("own" if role is UserRole.REP else "team")
    assert {item["category"] for item in body["replies"]} >= {"interested", "unclassified"}


def test_the_dashboard_counts_the_reps_failed_sends(db_session: Session, app: FastAPI) -> None:
    """A failed queue row of the rep's campaign shows in the failed figure."""
    campaign, _, rows = make_planned_messages(db_session)
    rows[0].status = OutreachMessageStatus.FAILED
    rows[0].attempts = 4
    db_session.flush()

    body = (
        _client(db_session, app, db_session.get(User, campaign.owner_id))
        .get("/notifications/dashboard")
        .json()
    )

    assert body["failed_sends"] == 1


def test_the_list_holds_only_own_alerts_newest_first_with_the_unread_count(
    db_session: Session, app: FastAPI
) -> None:
    """Another user's alert is not listed; the unread count covers all of the caller's alerts."""
    me = make_user(db_session)
    first = make_notification(db_session, user=me, title="First")
    make_notification(db_session, user=me, title="Second", read_at=None)
    make_notification(db_session, user=make_user(db_session), title="Someone else's")
    first.read_at = first.created_at
    db_session.flush()

    body = _client(db_session, app, me).get("/notifications").json()

    assert [item["title"] for item in body["items"]] == ["Second", "First"]
    assert body["unread_count"] == 1


def test_the_list_limit_cuts_the_items_but_not_the_unread_count(
    db_session: Session, app: FastAPI
) -> None:
    """With limit=1 only the newest alert is returned while the unread count stays 3."""
    me = make_user(db_session)
    for number in range(3):
        make_notification(db_session, user=me, title=f"Alert {number}")

    body = _client(db_session, app, me).get("/notifications", params={"limit": 1}).json()

    assert (len(body["items"]), body["unread_count"]) == (1, 3)


def test_type_filter_limits_items_and_unread_count(
    db_session: Session, app: FastAPI
) -> None:
    """A notification type filter scopes both the bell items and unread badge."""
    me = make_user(db_session)
    make_notification(db_session, user=me, type=NotificationType.NEW_REPLY)
    make_notification(db_session, user=me, type=NotificationType.FAILED_SEND)

    response = _client(db_session, app, me).get(
        "/notifications", params={"type": NotificationType.NEW_REPLY.value}
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["type"] for item in body["items"]] == [NotificationType.NEW_REPLY.value]
    assert body["unread_count"] == 1


def test_marking_one_alert_read_sets_its_time_once(db_session: Session, app: FastAPI) -> None:
    """Marking read stamps read_at; a second call keeps the first time (idempotent)."""
    me = make_user(db_session)
    alert = make_notification(db_session, user=me)
    client = _client(db_session, app, me)

    first = client.post(f"/notifications/{alert.id}/read")
    second = client.post(f"/notifications/{alert.id}/read")

    assert first.status_code == second.status_code == 200
    assert first.json()["read_at"] is not None
    assert second.json()["read_at"] == first.json()["read_at"]


def test_another_users_alert_is_not_found_and_stays_unread(
    db_session: Session, app: FastAPI
) -> None:
    """Marking someone else's alert returns 404, the same as a missing one, and changes nothing."""
    owner = make_user(db_session)
    alert = make_notification(db_session, user=owner)
    intruder = _client(db_session, app, make_user(db_session))

    response = intruder.post(f"/notifications/{alert.id}/read")

    assert response.status_code == 404
    assert response.json()["code"] == "notification_not_found"
    db_session.refresh(alert)
    assert alert.read_at is None


def test_mark_all_read_clears_only_the_callers_alerts(db_session: Session, app: FastAPI) -> None:
    """All of the caller's unread alerts are marked read; another user's stay unread."""
    me = make_user(db_session)
    other = make_user(db_session)
    make_notification(db_session, user=me)
    make_notification(db_session, user=me)
    theirs = make_notification(db_session, user=other)

    response = _client(db_session, app, me).post("/notifications/read-all")

    assert response.json() == {"updated": 2}
    db_session.refresh(theirs)
    assert theirs.read_at is None


def test_notify_adds_an_unread_alert_without_committing(db_session: Session) -> None:
    """notify() flushes one unread alert with the given fields; the title is cut to the column."""
    user = make_user(db_session)

    alert = services.notify(
        db_session,
        user_id=user.id,
        type=NotificationType.NEW_REPLY,
        title="x" * 400,
        link="/somewhere",
    )

    assert (alert.user_id, alert.type, alert.link, alert.read_at) == (
        user.id,
        NotificationType.NEW_REPLY,
        "/somewhere",
        None,
    )
    assert len(alert.title) == services.TITLE_LIMIT
    assert db_session.scalar(select(func.count()).select_from(Notification)) == 1


def test_a_second_failed_send_alert_for_the_same_message_is_not_added(
    db_session: Session,
) -> None:
    """The wrapper stays idempotent on top of notify(): one alert per failed message."""
    _, _, rows = make_planned_messages(db_session)

    assert services.notify_failed_send(db_session, rows[0]) is not None
    assert services.notify_failed_send(db_session, rows[0]) is None
