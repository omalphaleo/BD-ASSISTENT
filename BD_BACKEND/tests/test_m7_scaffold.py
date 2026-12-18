"""Scaffold tests for M7-A0: the frozen contract, the empty routers, the worker list, permissions.

Needed so both M7 lanes can rely on the shared seams: the provider switch and status rule, the
typed Graph errors, the token delete helper, the two empty routers mounted once in main.py, the
alert task module registered in the worker, and the new permission's roles. Nothing here talks to
Microsoft. All data is synthetic.
"""

import pytest
from factories.outreach import make_mailbox
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.models import UserRole
from app.core.permissions import PERMISSION_ROLES, Permission
from app.mail import connection_contracts as contracts
from app.mail.connection_contracts import (
    GRAPH_SCOPES,
    NOTIFY_MAILBOX_EVENT_TASK_NAME,
    GraphAuthError,
    GraphPermanentError,
    GraphThrottledError,
    GraphTransientError,
    MailboxConnectionStatus,
    MailProvider,
    delete_mailbox_token,
    graph_enabled,
    is_sendable,
)
from app.mail.connections_api import router as connections_router
from app.mail.mailbox_approval_api import router as approvals_router
from app.mail.models import MailboxToken
from app.main import app as real_app
from app.worker import app as worker_app


def _settings(monkeypatch: pytest.MonkeyPatch, provider: MailProvider) -> None:
    """Make the contract read a Settings object with the given provider (no real environment)."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/d")
    for name in ("MS_CLIENT_ID", "MS_CLIENT_SECRET", "MS_TENANT_ID", "MS_REDIRECT_URI"):
        monkeypatch.delenv(name, raising=False)
    # Mock mode needs no Microsoft values; graph mode is built directly to skip the env check.
    settings = Settings.model_construct(mail_provider=provider)
    monkeypatch.setattr(contracts, "get_settings", lambda: settings)


def test_graph_is_disabled_for_the_mock_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """MAIL_PROVIDER=mock: graph_enabled() is False, so the gate is not applied."""
    _settings(monkeypatch, MailProvider.MOCK)
    assert graph_enabled() is False


def test_graph_is_enabled_for_the_graph_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """MAIL_PROVIDER=graph: graph_enabled() is True."""
    _settings(monkeypatch, MailProvider.GRAPH)
    assert graph_enabled() is True


@pytest.mark.parametrize("status", list(MailboxConnectionStatus))
def test_only_an_approved_mailbox_is_sendable(status: MailboxConnectionStatus) -> None:
    """is_sendable() is True for approved and False for every other status."""
    assert is_sendable(status) is (status == MailboxConnectionStatus.APPROVED)


def test_scopes_are_exactly_the_four_approved_ones() -> None:
    """The app never requests a scope beyond the four named in the plan (T-470)."""
    assert GRAPH_SCOPES == ("Mail.Send", "Mail.ReadWrite", "offline_access", "User.Read")


def test_alert_task_name_is_the_agreed_string() -> None:
    """Mail queues the mailbox alert by this name; notifications registers the same name."""
    assert NOTIFY_MAILBOX_EVENT_TASK_NAME == "notifications.notify_mailbox_event"


def test_graph_errors_carry_their_retry_class() -> None:
    """Auth and permanent errors are not retryable; throttled and transient errors are."""
    assert GraphAuthError().retryable is False
    assert GraphPermanentError().retryable is False
    throttled = GraphThrottledError(retry_after_seconds=30)
    assert throttled.retryable is True
    assert throttled.retry_after_seconds == 30
    assert GraphTransientError().retryable is True
    assert GraphAuthError().reason == "reconnect_needed"


def test_delete_mailbox_token_removes_it_and_is_repeatable(db_session: Session) -> None:
    """Deleting returns True once and False the second time, leaving no token behind."""
    mailbox = make_mailbox(db_session)
    db_session.add(MailboxToken(mailbox_id=mailbox.id, encrypted_refresh_token=b"x", scope="s"))
    db_session.flush()

    assert delete_mailbox_token(db_session, mailbox.id) is True
    assert delete_mailbox_token(db_session, mailbox.id) is False


def test_the_two_m7_routers_are_mounted_and_both_have_routes() -> None:
    """Both routers are mounted in main.py and filled in (B3 filled the approvals one, A7 the
    connections one; their routes are checked in tests/test_mailbox_approval.py and
    tests/test_mail_connections_api.py)."""
    assert connections_router.routes != []
    assert approvals_router.routes != []
    # The OpenAPI paths are used because this Starlette keeps mounted routes without a `path`.
    paths = set(real_app.openapi()["paths"])
    assert any(p.startswith("/mailbox-connections") for p in paths)
    assert any(p.startswith("/mailbox-approvals") for p in paths)


def test_worker_lists_the_mailbox_alert_task_module() -> None:
    """The worker imports app.notifications.mailbox_tasks, so B4 only has to add the task."""
    assert "app.notifications.mailbox_tasks" in worker_app.import_paths


def test_connect_own_mailbox_is_for_reps_and_admins_only() -> None:
    """CONNECT_OWN_MAILBOX is granted to Rep and Admin, the only two roles (T-471, T-600)."""
    assert PERMISSION_ROLES[Permission.CONNECT_OWN_MAILBOX] == frozenset(
        {UserRole.REP, UserRole.ADMIN}
    )


def test_approvals_reuse_manage_mailboxes_which_stays_admin_only() -> None:
    """No separate approval permission exists; MANAGE_MAILBOXES (admin only) guards approvals."""
    assert PERMISSION_ROLES[Permission.MANAGE_MAILBOXES] == frozenset({UserRole.ADMIN})
    assert not [p for p in Permission if "approval" in p.value and "mailbox" in p.value]
