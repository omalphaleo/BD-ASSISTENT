"""Test that the tick skips a queue row another transaction holds, on a throwaway database (M5-A5).

Needed because the tick claims its rows with SELECT ... FOR UPDATE SKIP LOCKED, so a pause, a
resume or the sender (A7) holding a row must never block the scheduler (m5.md section 12). A row
lock is only visible between two real connections, which the normal db_session (one rolled-back
transaction) cannot show, so this module builds its own migrated database, commits real rows
into it and drops the database afterwards. Data is synthetic.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from alembic import command
from conftest import alembic_config
from factories.outreach import freeze_clock_at, make_startable_campaign
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.campaigns.models import EmailDraft
from app.content.models import EmailStructureStep
from app.core import clock
from app.core.models import User
from app.outreach import campaign_control as control
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.scheduler import scheduler_tick

WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)  # 10:00 in Kolkata, inside the window


@pytest.fixture(scope="module")
def isolated_engine(test_database_url: str) -> Iterator[Engine]:
    """A separate migrated database for this module, dropped when the module ends."""
    base = make_url(test_database_url)
    name = f"{base.database}_scheduler"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = base.set(database=name).render_as_string(hide_password=False)
    command.upgrade(alembic_config(url), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(autouse=True)
def _real_clock() -> Iterator[None]:
    """Give every test the real clock back afterwards."""
    yield
    clock.reset_offset()


def _first_email_ids(db: Session, campaign_id: uuid.UUID) -> list[uuid.UUID]:
    """Ids of the campaign's first-email queue rows, oldest first."""
    return list(
        db.scalars(
            select(OutreachMessage.id)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                OutreachMessage.campaign_id == campaign_id,
                EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
            )
            .order_by(OutreachMessage.created_at, OutreachMessage.id)
        )
    )


def test_a_row_locked_by_another_transaction_is_skipped_not_waited_for(
    isolated_engine: Engine,
) -> None:
    """A locked first email stays planned this tick; the next tick, after unlock, takes it."""
    freeze_clock_at(WEDNESDAY_10)
    with Session(isolated_engine) as setup:
        campaign = make_startable_campaign(setup, leads=2)
        setup.commit()
        control.start_campaign(setup, setup.get(User, campaign.owner_id), campaign.id)
        locked_id, free_id = _first_email_ids(setup, campaign.id)
    with Session(isolated_engine) as locker, Session(isolated_engine) as ticker:
        # Another transaction (a pause, or the sender in A7) holds this row's lock.
        locker.execute(
            select(OutreachMessage).where(OutreachMessage.id == locked_id).with_for_update()
        )
        result = scheduler_tick(ticker)  # returns at once instead of waiting for the lock
        assert result.ran is True
        assert ticker.get(OutreachMessage, free_id).status is OutreachMessageStatus.SCHEDULED
        assert ticker.get(OutreachMessage, locked_id).status is OutreachMessageStatus.PLANNED
        locker.rollback()  # release the lock
        scheduler_tick(ticker)
        ticker.expire_all()
        assert ticker.get(OutreachMessage, locked_id).status is OutreachMessageStatus.SCHEDULED
