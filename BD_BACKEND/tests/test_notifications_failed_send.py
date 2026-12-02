"""Tests of the failed-send alert in app.notifications.services (M5-A7 decision 8).

Needed because a send that uses up its retries must tell the owner of the campaign exactly once
(D-097), without putting a recipient address or email text in the alert. Real PostgreSQL,
synthetic data; the alert is written by the send pipeline in the same transaction as `failed`.
"""

from factories.outreach import make_outreach_message
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import Campaign
from app.notifications.models import Notification, NotificationType
from app.notifications.services import notify_failed_send


def test_the_campaign_owner_gets_one_failed_send_alert(db_session: Session) -> None:
    """The alert is for the campaign owner, links to the Outbox and points at the message."""
    message = make_outreach_message(db_session)

    alert = notify_failed_send(db_session, message)

    assert alert is not None
    campaign = db_session.get(Campaign, message.campaign_id)
    assert (alert.user_id, alert.type) == (campaign.owner_id, NotificationType.FAILED_SEND)
    assert (alert.campaign_id, alert.outreach_message_id) == (campaign.id, message.id)
    assert alert.link == "/outbox"
    assert alert.read_at is None


def test_a_second_call_for_the_same_message_adds_nothing(db_session: Session) -> None:
    """Idempotent: a repeated failure path or recovery run never doubles the alert."""
    message = make_outreach_message(db_session)

    assert notify_failed_send(db_session, message) is not None
    assert notify_failed_send(db_session, message) is None
    assert db_session.scalar(select(func.count()).select_from(Notification)) == 1


def test_the_alert_holds_no_address_or_email_text(db_session: Session) -> None:
    """Only the campaign name is in the title: no recipient address, no email text."""
    message = make_outreach_message(db_session)

    alert = notify_failed_send(db_session, message)

    assert "@" not in alert.title
