"""Test fixtures. Tests run against a real PostgreSQL with pgvector (never SQLite).

DATABASE_URL must point at a reachable server; a separate throwaway database named
"<name>_test" is created on it, so the development database is never touched.
Shared by every database test (migrations, models, health), which receive the URL of the
fresh test database through the test_database_url fixture.
"""

import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from procrastinate.periodic import PeriodicDeferrer
from sqlalchemy import Engine, create_engine, delete, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import ai_email_logger
from app.core.clock import real_now, reset_offset, set_admin_offset, set_offset
from app.core.models import ClockOffset, User, UserRole
from app.leads.models import Company, Person

BACKEND_DIR = Path(__file__).resolve().parent.parent

# A developer's AI_PROVIDER=ollama would make the "keyless" tests call a live local model. Set here,
# not in a fixture, because some test modules build Settings when they are imported. Tests of the
# Ollama path pass ai_provider explicitly.
os.environ["AI_PROVIDER"] = "groq"


@pytest.fixture(autouse=True)
def _email_log_in_tmp_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep drafting tests from writing to the developer's real AI email generation log."""
    monkeypatch.setattr(ai_email_logger, "LOG_DIR", tmp_path / "logs")


@pytest.fixture(autouse=True)
def _reset_admin_clock_offset() -> Iterator[None]:
    """Zero the process-wide admin test-clock offset around every test (M5-A2).

    A test that advances the persisted clock changes core.clock for the whole process; without
    this reset the shifted time would leak into the next test.
    """
    set_admin_offset(timedelta(0))
    yield
    set_admin_offset(timedelta(0))


@pytest.fixture(autouse=True)
def _mail_provider_is_mock_by_default(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Run every test in mock mail mode, whatever the developer's own environment says (M7-A4).

    A developer's `.env` may set MAIL_PROVIDER=graph to try the Microsoft connection; without this
    the send pipeline would take the Graph branch in every M5/M6 test (decision M7-D3: the gate
    and GraphSender apply only in graph mode). Tests of the Graph path switch it on explicitly
    (see tests/test_graph_sender.py); test_config.py sets its own environment.
    """
    monkeypatch.setenv("MAIL_PROVIDER", "mock")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def on_a_wednesday() -> None:
    """Move core.clock to Wednesday 03:00 UTC for a weekday-dependent estimate.

    03:00 UTC is still before or inside Wednesday's send window in the zones the app uses.

    Follow-up due dates roll weekends to Monday, so the calendar span of a "0,3,7" sequence is
    10 or 12 days depending on the weekday the test happens to run on. The autouse reset above
    clears the shift after the test.
    """
    wednesday = datetime(2026, 12, 16, 3, 0, tzinfo=UTC)
    set_admin_offset(wednesday - real_now())


@pytest.fixture(autouse=True)
def _no_periodic_jobs_in_test_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop Procrastinate's periodic deferrer inside in-process test workers (M5-A5).

    Once the scheduler tick is registered as a periodic task, any test that runs a worker on the
    in-memory connector would also defer a tick (and run it against the development database),
    changing the job count the M1 sample-job tests assert. The tick's own behaviour is tested by
    calling scheduler_tick directly, and its registration in a fresh interpreter
    (test_outreach_scheduler_worker.py), so nothing needs the deferrer in these workers.
    """

    async def no_periodic_deferrer(self: object) -> None:
        return None

    monkeypatch.setattr(PeriodicDeferrer, "worker", no_periodic_deferrer)


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Create a fresh "<name>_test" database once per run and return its SQLAlchemy URL.

    Fails the run (rather than skipping) if DATABASE_URL is not set, so a misconfigured
    environment can never look like a green test run.
    """
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.fail("DATABASE_URL must be set to run the tests (see BD_BACKEND/.env.example)")
    base = make_url(url)
    name = f"{base.database}_test"
    # AUTOCOMMIT: CREATE/DROP DATABASE cannot run inside a transaction block. The admin
    # connection uses the development database only to issue these two statements.
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return base.set(database=name).render_as_string(hide_password=False)


def alembic_config(url: str) -> Config:
    """Build an Alembic Config that targets the given database URL instead of DATABASE_URL."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    # A bare % would be treated as ConfigParser interpolation, so it is doubled.
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture(scope="module")
def migrated_engine(test_database_url: str) -> Iterator[Engine]:
    """Migrate the shared test database to head once per module and yield an engine for it."""
    command.upgrade(alembic_config(test_database_url), "head")
    engine = create_engine(test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(migrated_engine: Engine) -> Iterator[Session]:
    """Yield a Session whose work is rolled back after each test.

    The session runs inside an outer transaction and uses SAVEPOINTs, so the constraint
    errors tests provoke do not poison the connection and no row persists between tests.
    """
    with migrated_engine.connect() as connection:
        outer = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            outer.rollback()


@pytest.fixture
def assert_rejected(db_session: Session) -> Callable[[object, str], None]:
    """Return check(row, constraint): adding row must fail on the named database constraint.

    The insert runs in a SAVEPOINT, so the failed statement is undone while rows added
    earlier in the same test (fixtures, other checks) stay in place. A plain
    session.rollback() would also undo those earlier rows.
    """

    def check(row: object, constraint: str) -> None:
        with pytest.raises(IntegrityError, match=constraint), db_session.begin_nested():
            db_session.add(row)
            db_session.flush()

    return check


@pytest.fixture
def user(db_session: Session) -> User:
    """Insert and return a synthetic rep user for foreign keys to users."""
    user = User(email="rep@example.com", password_hash="not-a-real-hash", role=UserRole.REP)
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture
def company(db_session: Session) -> Company:
    """Insert and return a synthetic company."""
    company = Company(name="Acme Test Co", normalized_name="acme test co", domain="acme.example")
    db_session.add(company)
    db_session.flush()
    return company


@pytest.fixture
def person(db_session: Session, company: Company) -> Person:
    """Insert and return a synthetic person who works at the synthetic company."""
    person = Person(first_name="Jane", last_name="Doe", company_id=company.id)
    db_session.add(person)
    db_session.flush()
    return person


@pytest.fixture
def just_before_a_slot(db_session: Session) -> Iterator[None]:
    """Make now() Wednesday 9 December 2026, 10:14:50 in Kolkata, for tests that resume.

    Resume waits for a 15-minute slot inside the sending window, so without this a test would
    depend on the time of day. Ten seconds before the 10:15 slot, the 30 s warm-up is still what
    decides the first send. A saved test-clock offset left behind by another test is removed (the
    API would reload it); the delete is rolled back with the test.
    """
    db_session.execute(delete(ClockOffset))
    set_admin_offset(timedelta(0))
    set_offset(datetime(2026, 12, 9, 4, 44, 50, tzinfo=UTC) - real_now())
    yield
    reset_offset()
