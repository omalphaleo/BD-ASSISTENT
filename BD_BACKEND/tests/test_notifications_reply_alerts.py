"""Tests of the new-reply alerts and the notify job (M6-B1, D-095, M6 decisions 3, 4, 6, 7).

Needed because a reply must reach the campaign owner and a different lead owner exactly once,
never a manager, never for out-of-office, and never with an address or reply text in the title.
Real PostgreSQL, synthetic rows built with the factories (the triage that creates them in
production is M6-A5, not yet built).
"""

import uuid

from factories.campaigns import make_campaign
from factories.common import next_number
from factories.core import make_user
from factories.leads import make_person
from factories.mail import make_inbound_message, make_mail_thread, make_reply_classification
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.core.models import User, UserRole
from app.mail.models import InboundMessage, MailThread, ReplyCategory
from app.notifications import reply_tasks
from app.notifications.models import Notification, NotificationType
from app.notifications.reply_alerts import notify_new_reply, reply_alert_title


def _reply(
    db: Session,
    category: ReplyCategory = ReplyCategory.INTERESTED,
    *,
    owner: User | None = None,
    lead_owner: User | None = None,
) -> InboundMessage:
    """A classified reply in a campaign owned by `owner`, about a lead owned by `lead_owner`."""
    # Campaign names are unique (case-insensitive), so each reply gets its own.
    campaign = make_campaign(db, name=f"Q1 Outreach {next_number()}", owner=owner)
    person = make_person(db, owner_id=lead_owner.id if lead_owner else None)
    thread = make_mail_thread(db, person=person, campaign=campaign)
    inbound = make_inbound_message(db, thread=thread)
    make_reply_classification(db, inbound=inbound, category=category)
    return inbound


def _campaign_name(db: Session, inbound: InboundMessage) -> str:
    """Name of the campaign the reply belongs to."""
    thread = db.get(MailThread, inbound.thread_id)
    return db.get(Campaign, thread.campaign_id).name


def _alerts(db: Session, inbound: InboundMessage) -> list[Notification]:
    return list(
        db.scalars(select(Notification).where(Notification.inbound_message_id == inbound.id))
    )


def test_the_campaign_owner_gets_one_alert_with_a_deep_link(db_session: Session) -> None:
    """No lead owner: only the campaign owner is told, linking to the reply."""
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner)

    assert notify_new_reply(db_session, inbound.id) == 1

    (alert,) = _alerts(db_session, inbound)
    assert (alert.user_id, alert.type) == (owner.id, NotificationType.NEW_REPLY)
    assert alert.link == f"/replies/{inbound.id}"
    assert alert.campaign_id is not None
    assert alert.title == f"New reply in campaign {_campaign_name(db_session, inbound)}: interested"


def test_a_different_lead_owner_is_told_too(db_session: Session) -> None:
    """Campaign owner and a different lead owner each get one alert (D-095)."""
    owner, lead_owner = make_user(db_session), make_user(db_session)
    inbound = _reply(db_session, owner=owner, lead_owner=lead_owner)

    assert notify_new_reply(db_session, inbound.id) == 2
    assert {a.user_id for a in _alerts(db_session, inbound)} == {owner.id, lead_owner.id}


def test_one_person_who_is_both_owners_gets_a_single_alert(db_session: Session) -> None:
    """Campaign owner equal to lead owner: one alert, not two."""
    owner = make_user(db_session)
    inbound = _reply(db_session, owner=owner, lead_owner=owner)

    assert notify_new_reply(db_session, inbound.id) == 1


def test_a_manager_gets_no_alert(db_session: Session) -> None:
    """Managers see replies in the overview only: a manager who is neither owner is not alerted."""
    manager = make_user(db_session, role=UserRole.MANAGER)
    inbound = _reply(db_session, owner=make_user(db_session))

    notify_new_reply(db_session, inbound.id)

    assert manager.id not in {a.user_id for a in _alerts(db_session, inbound)}


def test_a_deactivated_owner_is_skipped_without_a_fallback(db_session: Session) -> None:
    """A deactivated campaign owner gets nothing; the call returns 0 and raises nothing."""
    owner = make_user(db_session, is_active=False)
    inbound = _reply(db_session, owner=owner)

    assert notify_new_reply(db_session, inbound.id) == 0
    assert _alerts(db_session, inbound) == []


def test_out_of_office_creates_no_alert(db_session: Session) -> None:
    """Out-of-office is timeline only (M6 decision 4): no alert."""
    inbound = _reply(db_session, ReplyCategory.OUT_OF_OFFICE)

    assert notify_new_reply(db_session, inbound.id) == 0


def test_unclear_and_unclassified_use_the_label_wording(db_session: Session) -> None:
    """The rep is asked to label the reply (D-094), without a category in the title."""
    for category in (ReplyCategory.UNCLEAR, ReplyCategory.UNCLASSIFIED):
        inbound = _reply(db_session, category)
        notify_new_reply(db_session, inbound.id)
        (alert,) = _alerts(db_session, inbound)
        assert alert.title == f"Label this reply in campaign {_campaign_name(db_session, inbound)}"


def test_every_other_category_alerts(db_session: Session) -> None:
    """Interested, not now, not interested, wrong person and unsubscribe all alert."""
    for category in (
        ReplyCategory.INTERESTED,
        ReplyCategory.NOT_NOW,
        ReplyCategory.NOT_INTERESTED,
        ReplyCategory.WRONG_PERSON,
        ReplyCategory.UNSUBSCRIBE,
    ):
        assert notify_new_reply(db_session, _reply(db_session, category).id) == 1


def test_a_second_run_adds_nothing(db_session: Session) -> None:
    """A retried job is idempotent per user and reply."""
    inbound = _reply(db_session, owner=make_user(db_session), lead_owner=make_user(db_session))

    assert notify_new_reply(db_session, inbound.id) == 2
    assert notify_new_reply(db_session, inbound.id) == 0
    assert len(_alerts(db_session, inbound)) == 2


def test_missing_reply_or_classification_adds_nothing(db_session: Session) -> None:
    """An erased reply, or one without a classification yet, is a quiet no-op."""
    unclassified = make_inbound_message(db_session)

    assert notify_new_reply(db_session, uuid.uuid4()) == 0
    assert notify_new_reply(db_session, unclassified.id) == 0


def test_the_title_holds_no_address_or_reply_text(db_session: Session) -> None:
    """Only campaign name and category: no sender address, no body text."""
    inbound = _reply(db_session)
    inbound.body_text = "secret body words"
    db_session.flush()

    notify_new_reply(db_session, inbound.id)

    (alert,) = _alerts(db_session, inbound)
    assert "@" not in alert.title and "secret" not in alert.title
    assert inbound.from_address not in alert.title


def test_alert_title_wording() -> None:
    """The title builder is pure: label wording for unclear, category wording otherwise."""
    assert reply_alert_title("X", ReplyCategory.NOT_NOW) == "New reply in campaign X: not now"
    assert reply_alert_title("X", ReplyCategory.UNCLEAR) == "Label this reply in campaign X"


def test_the_job_is_registered_under_the_agreed_name() -> None:
    """The task carries the name the mail pipeline queues, and the lock is per reply."""
    first, second = uuid.uuid4(), uuid.uuid4()

    assert reply_tasks.notify_reply_task.name == "notifications.notify_reply"
    assert reply_tasks.notify_reply_queueing_lock(first) != reply_tasks.notify_reply_queueing_lock(
        second
    )
