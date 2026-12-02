"""Test that two workers never send the same message, on a throwaway database (M5-A7).

Needed because the claim uses SELECT ... FOR UPDATE SKIP LOCKED and a `sending` status
(m5.md section 15: "two workers never send the same message"). A row lock only shows between
real connections, which the normal db_session (one rolled-back transaction) cannot show, so this
module builds its own migrated database, commits real rows into it, runs two workers at the same
moment in threads, and drops the database afterwards. Data is synthetic; the mock sender
transmits nothing.
"""

import threading
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from alembic import command
from conftest import alembic_config
from factories.outreach import freeze_clock_at, make_startable_campaign
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.campaigns.models import EmailDraft
from app.content.models import EmailStructureStep
from app.core import clock
from app.core.models import User
from app.leads.models import Touch
from app.mail.models import OutboxMessage
from app.outreach import campaign_control as control
from app.outreach.models import OutreachMessage, OutreachMessageStatus
from app.outreach.scheduler import scheduler_tick
from app.outreach.sending import SendRunResult, send_message

WEDNESDAY_10 = datetime(2026, 12, 9, 4, 30, tzinfo=UTC)  # 10:00 in Kolkata, inside the window


@pytest.fixture(scope="module")
def isolated_engine(test_database_url: str) -> Iterator[Engine]:
    """A separate migrated database for this module, dropped when the module ends."""
    base = make_url(test_database_url)
    name = f"{base.database}_sending"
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


def test_two_workers_sending_the_same_row_make_exactly_one_email(isolated_engine: Engine) -> None:
    """Both workers call send_message for one due row at the same moment: one sends, one skips."""
    freeze_clock_at(WEDNESDAY_10)
    with Session(isolated_engine) as setup:
        campaign = make_startable_campaign(setup)
        setup.commit()
        control.start_campaign(setup, setup.get(User, campaign.owner_id), campaign.id)
        scheduler_tick(setup)
        row_id = setup.scalars(
            select(OutreachMessage.id)
            .join(EmailDraft, EmailDraft.id == OutreachMessage.draft_id)
            .where(
                OutreachMessage.campaign_id == campaign.id,
                EmailDraft.step == EmailStructureStep.FIRST_EMAIL,
            )
        ).one()
    barrier = threading.Barrier(2)
    results: list[SendRunResult] = []

    def worker(label: str) -> None:
        with Session(isolated_engine, expire_on_commit=False) as session:
            barrier.wait()  # start both at once
            results.append(send_message(session, row_id, label))

    threads = [threading.Thread(target=worker, args=(f"worker-{n}",)) for n in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(run.claimed for run in results) == [False, True]
    with Session(isolated_engine) as check:
        assert check.get(OutreachMessage, row_id).status is OutreachMessageStatus.SENT
        assert check.scalar(select(func.count()).select_from(OutboxMessage)) == 1
        assert check.scalar(select(func.count()).select_from(Touch)) == 1
