"""Tests of the mailbox alerts and the alert job (M7-B4).

Needed because the Mailbox Approval Gate is only usable if Admins hear of a pending mailbox and
the owner hears of each decision exactly once, with no address, token or note in the text.
Real PostgreSQL, synthetic rows from the factories; no Microsoft call and no queue is used.
"""

import contextlib
import uuid
from collections.abc import Callable

import pytest
from factories.core import make_user
from factories.outreach import make_mailbox
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.core.models import User, UserRole
from app.mail.connection_contracts import NOTIFY_MAILBOX_EVENT_TASK_NAME, MailboxEvent
from app.notifications import mailbox_tasks
from app.notifications.mailbox_alerts import notify_mailbox_event, pending_approval_title
from app.notifications.models import Notification, NotificationType
from app.outreach.models import Mailbox

ADDRESS_MARKER = "distinctive.owner"  # every test mailbox address starts with this


def _admin(db: Session, **overrides: object) -> User:
    return make_user(db, role=UserRole.ADMIN, **overrides)


def _owned_mailbox(db: Session, owner: User) -> Mailbox:
    """A mailbox with a recognisable address, so tests can prove it never leaks into alerts."""
    return make_mailbox(db, owner=owner, address=f"{ADDRESS_MARKER}.{owner.id}@example.com")


def _alerts(db: Session, user: User) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.user_id == user.id)))


def test_connected_pending_alerts_every_active_admin_with_the_rep_name(db_session: Session) -> None:
    """A Rep connects: each active admin gets one alert naming the Rep, linking to approvals."""
    rep = make_user(db_session, name="Riya Rep")
    first, second = _admin(db_session), _admin(db_session)
    _admin(db_session, is_active=False)
    mailbox = _owned_mailbox(db_session, rep)

    added = notify_mailbox_event(db_session, mailbox.id, MailboxEvent.CONNECTED_PENDING, rep.id)

    assert added == 2
    for admin in (first, second):
        (alert,) = _alerts(db_session, admin)
        assert alert.type == NotificationType.MAILBOX_PENDING_APPROVAL
        assert alert.title == pending_approval_title("Riya Rep")
        assert alert.link == "/admin/mailboxes"
    assert _alerts(db_session, rep) == []


def test_connected_pending_without_a_rep_name_uses_a_neutral_label(db_session: Session) -> None:
    """The Rep has no display name: the title falls back to 'A Rep', never the email."""
    rep = make_user(db_session)
    admin = _admin(db_session)
    mailbox = _owned_mailbox(db_session, rep)

    notify_mailbox_event(db_session, mailbox.id, MailboxEvent.CONNECTED_PENDING)

    (alert,) = _alerts(db_session, admin)
    assert alert.title.startswith("A Rep connected")


@pytest.mark.parametrize(
    ("event", "word"),
    [
        (MailboxEvent.APPROVED, "approved"),
        (MailboxEvent.REJECTED, "rejected"),
        (MailboxEvent.REVOKED, "revoked"),
    ],
)
def test_a_decision_alerts_the_owner_only(
    db_session: Session, event: MailboxEvent, word: str
) -> None:
    """Approve, reject or revoke by an admin: only the owner is told, and not the admins."""
    owner, admin = make_user(db_session), _admin(db_session)
    mailbox = _owned_mailbox(db_session, owner)

    added = notify_mailbox_event(db_session, mailbox.id, event, admin.id)

    assert added == 1
    (alert,) = _alerts(db_session, owner)
    assert alert.type == NotificationType.MAILBOX_DECIDED
    assert alert.title == f"Your mailbox was {word}"
    assert alert.link == "/mailboxes"
    assert _alerts(db_session, admin) == []


def test_an_owner_is_not_alerted_about_their_own_decision(db_session: Session) -> None:
    """An admin revokes their own mailbox: no self-alert for a decision."""
    admin = _admin(db_session)
    mailbox = _owned_mailbox(db_session, admin)

    assert notify_mailbox_event(db_session, mailbox.id, MailboxEvent.REVOKED, admin.id) == 0
    assert _alerts(db_session, admin) == []


def test_needs_reconnect_always_alerts_the_owner(db_session: Session) -> None:
    """A system event with no actor, and even with the owner as actor, still alerts the owner."""
    owner = _admin(db_session)
    mailbox = _owned_mailbox(db_session, owner)

    assert notify_mailbox_event(db_session, mailbox.id, MailboxEvent.NEEDS_RECONNECT) == 1
    # Different title and type than a decision, so not deduped; a repeat while unread is.
    assert notify_mailbox_event(db_session, mailbox.id, MailboxEvent.NEEDS_RECONNECT, owner.id) == 0
    (alert,) = _alerts(db_session, owner)
    assert alert.type == NotificationType.MAILBOX_NEEDS_RECONNECT
    assert alert.title == "Your mailbox needs to be reconnected"


def test_a_repeated_event_adds_nothing_while_unread_but_alerts_after_reading(
    db_session: Session,
) -> None:
    """Dedupe: same event twice -> one alert; once read, the next identical event alerts again."""
    owner, admin = make_user(db_session), _admin(db_session)
    mailbox = _owned_mailbox(db_session, owner)

    assert notify_mailbox_event(db_session, mailbox.id, MailboxEvent.APPROVED, admin.id) == 1
    assert notify_mailbox_event(db_session, mailbox.id, MailboxEvent.APPROVED, admin.id) == 0

    _alerts(db_session, owner)[0].read_at = now()
    db_session.flush()
    assert notify_mailbox_event(db_session, mailbox.id, MailboxEvent.APPROVED, admin.id) == 1
    assert len(_alerts(db_session, owner)) == 2


def test_two_reps_pending_at_once_each_alert_the_admin(db_session: Session) -> None:
    """Different Reps give different titles, so an admin sees both pending connections."""
    admin = _admin(db_session)
    for name in ("Asha", "Bela"):
        rep = make_user(db_session, name=name)
        notify_mailbox_event(
            db_session, _owned_mailbox(db_session, rep).id, MailboxEvent.CONNECTED_PENDING
        )

    assert len(_alerts(db_session, admin)) == 2


def test_inactive_or_missing_owner_and_missing_mailbox_alert_nobody(db_session: Session) -> None:
    """Inactive owner, unowned mailbox and unknown id all return 0 without error."""
    inactive = make_user(db_session, is_active=False)
    assert (
        notify_mailbox_event(
            db_session, _owned_mailbox(db_session, inactive).id, MailboxEvent.APPROVED
        )
        == 0
    )
    assert notify_mailbox_event(db_session, make_mailbox(db_session).id, MailboxEvent.REVOKED) == 0
    assert notify_mailbox_event(db_session, uuid.uuid4(), MailboxEvent.NEEDS_RECONNECT) == 0


def test_no_alert_holds_an_address_or_note(db_session: Session) -> None:
    """Every alert kind is free of the mailbox address, the admin's note and any token text."""
    owner, admin = make_user(db_session, name="Riya Rep"), _admin(db_session)
    mailbox = _owned_mailbox(db_session, owner)
    mailbox.status_note = "private reason: contains a name"
    db_session.flush()

    for event in MailboxEvent:
        notify_mailbox_event(db_session, mailbox.id, event, admin.id)

    texts = [
        f"{alert.title} {alert.link}"
        for user in (owner, admin)
        for alert in _alerts(db_session, user)
    ]
    assert texts
    for text in texts:
        assert ADDRESS_MARKER not in text
        assert "private reason" not in text
        assert "token" not in text.lower()


@pytest.fixture
def run_task(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Run the alert job against the test session (it stands in for the worker's own session)."""
    monkeypatch.setattr(
        mailbox_tasks, "_session_factory", lambda: lambda: contextlib.nullcontext(db_session)
    )
    return mailbox_tasks.notify_mailbox_event_task


def test_the_task_is_registered_under_the_contract_name() -> None:
    """The name `mail` and `outreach` queue by string is the one this module registers."""
    assert mailbox_tasks.notify_mailbox_event_task.name == NOTIFY_MAILBOX_EVENT_TASK_NAME


def test_the_task_accepts_the_payloads_queued_by_b3_and_a4(
    db_session: Session, run_task: Callable[..., None]
) -> None:
    """String ids as B3 sends them (with actor) and as A4 sends them (without) both work."""
    owner, admin = make_user(db_session), _admin(db_session)
    mailbox = _owned_mailbox(db_session, owner)

    run_task(mailbox_id=str(mailbox.id), event="approved", actor_user_id=str(admin.id))
    run_task(mailbox_id=str(mailbox.id), event="needs_reconnect")

    kinds = {alert.type for alert in _alerts(db_session, owner)}
    assert kinds == {NotificationType.MAILBOX_DECIDED, NotificationType.MAILBOX_NEEDS_RECONNECT}


def test_the_task_ignores_an_unknown_event_and_sends_no_email(
    db_session: Session, run_task: Callable[..., None]
) -> None:
    """An unknown event name adds nothing and does not raise; saved alerts have no email copy."""
    owner = make_user(db_session)
    mailbox = _owned_mailbox(db_session, owner)

    run_task(mailbox_id=str(mailbox.id), event="something_new")
    assert _alerts(db_session, owner) == []

    run_task(mailbox_id=str(mailbox.id), event="needs_reconnect")
    assert all(alert.emailed_at is None for alert in _alerts(db_session, owner))
