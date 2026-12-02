"""Tests of recovery for messages stuck in `sending` on a real PostgreSQL (M5-A7).

Needed because a worker can die between claiming a row and finishing it: the row must not stay
`sending` for ever, and must never produce a second email. Recovery resets a row with no stored
copy so it is sent again, finishes a row whose copy was already stored (touch and
last_contacted_at included), leaves a fresh claim alone, and does nothing the second time.
Data is synthetic; the clock is set with `freeze_clock_at`.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from factories.outreach import freeze_clock_at, make_startable_campaign
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.campaigns.models import EmailDraft
from app.content.models import EmailStructureStep
from app.core import clock
from app.core.models import User
from app.leads.models import Person, Touch
from app.mail.models import OutboxMessage
from app.mail.senders import deliver_message
from app.outreach import campaign_control as control
from app.outreach.contracts import SendOutcome
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.recovery import STUCK_TIMEOUT, RecoveryResult, recover_stuck
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import claim_message, send_message

WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)  # 10:00 in Kolkata, inside the window
Status = OutreachMessageStatus


@pytest.fixture(autouse=True)
def _real_clock() -> Iterator[None]:
    """Give every test the real clock back afterwards."""
    yield
    clock.reset_offset()


def _first_email(db: Session) -> OutreachMessage:
    """The scheduled first email of a started one-lead campaign, at WEDNESDAY_10."""
    freeze_clock_at(WEDNESDAY_10)
    campaign = make_startable_campaign(db)
    control.start_campaign(db, db.get(User, campaign.owner_id), campaign.id)
    scheduler_tick(db)
    return db.scalars(
        select(OutreachMessage)
        .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
        .where(
            OutreachMessage.campaign_id == campaign.id,
            EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
        )
    ).one()


def _copies(db: Session) -> int:
    """How many Outbox copies exist."""
    return db.scalar(select(func.count()).select_from(OutboxMessage)) or 0


def _make_stuck(db: Session, message: OutreachMessage, minutes: int) -> None:
    """Leave the row as a dead worker would: `sending`, claimed `minutes` ago."""
    message.status = Status.SENDING
    message.claimed_by = "dead-worker"
    message.claimed_at = clock.now() - timedelta(minutes=minutes)
    db.flush()


def test_a_stuck_row_with_no_copy_is_reset_and_then_sent_once(db_session: Session) -> None:
    """Worker died after the claim: recovery resets the row; the next send makes one email."""
    message = _first_email(db_session)
    assert claim_message(db_session, message.id, "dead-worker") is True  # phase 1 only
    message.claimed_at = clock.now() - STUCK_TIMEOUT - timedelta(minutes=1)
    db_session.flush()

    result = recover_stuck(db_session)

    assert result == RecoveryResult(reset=1, finished=0)
    assert message.status is Status.SCHEDULED
    assert (message.claimed_by, message.claimed_at) == (None, None)
    assert message.attempts == 0  # a crash is not a failed attempt
    assert send_message(db_session, message.id, "worker-2").outcome is SendOutcome.SENT
    assert _copies(db_session) == 1


def test_a_stuck_row_whose_copy_was_stored_is_finished_not_sent_again(
    db_session: Session,
) -> None:
    """Worker died after storing the email: recovery marks it sent with the touch; no 2nd copy."""
    message = _first_email(db_session)
    deliver_message(db_session, message)  # the email was handed over before the crash...
    _make_stuck(db_session, message, minutes=30)  # ...but the row never got its result

    result = recover_stuck(db_session)

    assert result == RecoveryResult(reset=0, finished=1)
    copy = db_session.scalars(select(OutboxMessage)).one()
    assert (message.status, message.sent_at) == (Status.SENT, copy.created_at)
    assert db_session.scalar(select(func.count()).select_from(Touch)) == 1
    assert db_session.get(Person, message.person_id).last_contacted_at == copy.created_at
    assert send_message(db_session, message.id, "worker-2").claimed is False
    assert _copies(db_session) == 1


def test_a_recent_claim_is_left_alone(db_session: Session) -> None:
    """A row claimed a few minutes ago is still being worked on; recovery must not touch it."""
    message = _first_email(db_session)
    _make_stuck(db_session, message, minutes=5)

    assert recover_stuck(db_session) == RecoveryResult()
    assert (message.status, message.claimed_by) == (Status.SENDING, "dead-worker")


def test_running_recovery_twice_changes_nothing_the_second_time(db_session: Session) -> None:
    """Recovery is idempotent: the second run finds nothing stuck."""
    message = _first_email(db_session)
    _make_stuck(db_session, message, minutes=30)

    assert recover_stuck(db_session) == RecoveryResult(reset=1, finished=0)
    assert recover_stuck(db_session) == RecoveryResult()
