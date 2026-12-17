"""Tests for mail/graph_tokens.py: refresh-token to access-token handling (M7-A3).

Needed to prove the access token is cached in memory and refreshed before it expires, that a
rotated refresh token is saved and committed, and that a missing, undecryptable or refused refresh
token becomes GraphAuthError (reconnect) without leaking anything. Runs on the real test database
(the token store needs it); Microsoft is replaced by a fake `refresh` function, and the expiry is
driven with the injected clock (core.clock.set_offset), never real waiting.
"""

import logging
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from factories.outreach import make_mailbox
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.config import Settings
from app.core import clock
from app.mail import graph_tokens, token_crypto
from app.mail.connection_contracts import (
    GraphAuthError,
    GraphThrottledError,
    GraphTransientError,
)
from app.mail.graph_client import TokenGrant
from app.mail.graph_tokens import EXPIRY_MARGIN, client_for_mailbox, get_access_token
from app.mail.token_store import load_refresh_token, save_refresh_token

STORED = "synthetic-refresh-token"
ROTATED = "synthetic-refresh-token-rotated"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Configure a throwaway encryption key and empty the process-wide token cache and clock."""
    settings = Settings.model_construct(
        mail_token_encryption_key=SecretStr(Fernet.generate_key().decode()),
        mail_token_encryption_key_version=1,
        mail_token_encryption_key_previous=None,
    )
    monkeypatch.setattr(token_crypto, "get_settings", lambda: settings)
    graph_tokens._cache.clear()
    yield
    graph_tokens._cache.clear()
    clock.reset_offset()


class FakeMicrosoft:
    """Stands in for the token endpoint: counts calls and answers with scripted grants.

    `grants` are returned in order (the last repeats); an Exception in the list is raised.
    """

    def __init__(self, *grants: TokenGrant | Exception) -> None:
        self.grants = list(grants)
        self.refresh_tokens_seen: list[str] = []

    def __call__(self, refresh_token: str) -> TokenGrant:
        self.refresh_tokens_seen.append(refresh_token)
        grant = self.grants.pop(0) if len(self.grants) > 1 else self.grants[0]
        if isinstance(grant, Exception):
            raise grant
        return grant


def grant(
    access: str = "access-1", *, rotated: str | None = None, expires: int = 3600
) -> TokenGrant:
    """A synthetic refresh answer."""
    return TokenGrant(access_token=access, expires_in_seconds=expires, refresh_token=rotated)


@pytest.fixture
def factory(db_session: Session) -> Callable[[], Session]:
    """A session factory on the test connection, so commits stay inside the rolled-back test."""

    def build() -> Session:
        return Session(bind=db_session.get_bind(), join_transaction_mode="create_savepoint")

    return build


@pytest.fixture
def mailbox_id(db_session: Session) -> uuid.UUID:
    """A mailbox that has a stored (encrypted) refresh token."""
    mailbox = make_mailbox(db_session)
    save_refresh_token(db_session, mailbox.id, STORED, "Mail.Send")
    db_session.flush()
    return mailbox.id


def fetch(
    mailbox_id: uuid.UUID,
    microsoft: FakeMicrosoft,
    factory: Callable[[], Session],
    *,
    force: bool = False,
) -> str:
    """get_access_token wired to the fake Microsoft and the test database."""
    return get_access_token(
        mailbox_id, force_refresh=force, refresh=microsoft, session_factory=factory
    )


def test_first_call_refreshes_and_the_second_uses_the_cache(
    mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """Two calls close together make one Microsoft call and return the same access token."""
    microsoft = FakeMicrosoft(grant())
    assert fetch(mailbox_id, microsoft, factory) == "access-1"
    assert fetch(mailbox_id, microsoft, factory) == "access-1"
    assert microsoft.refresh_tokens_seen == [STORED]


def test_the_token_is_refreshed_a_minute_before_it_expires(
    mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """Just outside the safety margin the cache is used; inside it, a new refresh happens."""
    microsoft = FakeMicrosoft(grant("access-1", expires=3600), grant("access-2", expires=3600))
    fetch(mailbox_id, microsoft, factory)
    clock.set_offset(timedelta(seconds=3600) - EXPIRY_MARGIN - timedelta(seconds=5))
    assert fetch(mailbox_id, microsoft, factory) == "access-1"
    clock.set_offset(timedelta(seconds=3600) - EXPIRY_MARGIN + timedelta(seconds=5))
    assert fetch(mailbox_id, microsoft, factory) == "access-2"
    assert len(microsoft.refresh_tokens_seen) == 2


def test_force_refresh_bypasses_the_cache(
    mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """After a 401 the client forces a refresh even though the cached token looks valid."""
    microsoft = FakeMicrosoft(grant("access-1"), grant("access-2"))
    fetch(mailbox_id, microsoft, factory)
    assert fetch(mailbox_id, microsoft, factory, force=True) == "access-2"
    assert fetch(mailbox_id, microsoft, factory) == "access-2"  # the new one is now cached


def test_a_rotated_refresh_token_is_saved_and_committed(
    db_session: Session, mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """When Microsoft rotates the refresh token, the new one replaces the stored one."""
    fetch(mailbox_id, FakeMicrosoft(grant(rotated=ROTATED)), factory)
    db_session.expire_all()
    assert load_refresh_token(db_session, mailbox_id) == ROTATED


def test_the_next_refresh_uses_the_rotated_token(
    mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """After a rotation the following refresh presents the new refresh token, not the old one."""
    microsoft = FakeMicrosoft(grant("a1", rotated=ROTATED), grant("a2"))
    fetch(mailbox_id, microsoft, factory)
    fetch(mailbox_id, microsoft, factory, force=True)
    assert microsoft.refresh_tokens_seen == [STORED, ROTATED]


def test_an_unchanged_refresh_token_is_left_alone(
    db_session: Session, mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """No rotation (None) or the same value returned: the stored row is not rewritten."""
    fetch(mailbox_id, FakeMicrosoft(grant(rotated=None)), factory)
    fetch(mailbox_id, FakeMicrosoft(grant(rotated=STORED)), factory, force=True)
    db_session.expire_all()
    assert load_refresh_token(db_session, mailbox_id) == STORED


def test_a_mailbox_without_a_token_needs_reconnect_and_calls_nobody(
    db_session: Session, factory: Callable[[], Session]
) -> None:
    """Never connected or revoked (no token row): GraphAuthError, and Microsoft is not called."""
    microsoft = FakeMicrosoft(grant())
    with pytest.raises(GraphAuthError) as caught:
        fetch(make_mailbox(db_session).id, microsoft, factory)
    assert caught.value.reason == "reconnect_needed"
    assert microsoft.refresh_tokens_seen == []


def test_an_undecryptable_token_needs_reconnect(
    mailbox_id: uuid.UUID, factory: Callable[[], Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A token written under a key that is no longer configured raises GraphAuthError."""
    other_key = Settings.model_construct(
        mail_token_encryption_key=SecretStr(Fernet.generate_key().decode()),
        mail_token_encryption_key_version=1,
        mail_token_encryption_key_previous=None,
    )
    monkeypatch.setattr(token_crypto, "get_settings", lambda: other_key)
    microsoft = FakeMicrosoft(grant())
    with pytest.raises(GraphAuthError):
        fetch(mailbox_id, microsoft, factory)
    assert microsoft.refresh_tokens_seen == []


def test_a_refused_grant_raises_and_clears_the_cache(
    mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """invalid_grant on a forced refresh raises GraphAuthError and the old token is not reused."""
    microsoft = FakeMicrosoft(grant("access-1"), GraphAuthError())
    fetch(mailbox_id, microsoft, factory)
    with pytest.raises(GraphAuthError):
        fetch(mailbox_id, microsoft, factory, force=True)
    with pytest.raises(GraphAuthError):  # no stale access-1 is served from the cache
        fetch(mailbox_id, microsoft, factory)


def test_a_transient_or_throttled_refresh_propagates_and_keeps_the_cache(
    mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """Retryable Microsoft failures pass through unchanged; the valid cached token survives."""
    microsoft = FakeMicrosoft(grant("access-1"), GraphTransientError(), GraphThrottledError(9))
    fetch(mailbox_id, microsoft, factory)
    with pytest.raises(GraphTransientError):
        fetch(mailbox_id, microsoft, factory, force=True)
    with pytest.raises(GraphThrottledError) as caught:
        fetch(mailbox_id, microsoft, factory, force=True)
    assert caught.value.retry_after_seconds == 9
    assert fetch(mailbox_id, microsoft, factory) == "access-1"


def test_each_mailbox_has_its_own_cache_entry(
    db_session: Session, mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """Two mailboxes never share an access token."""
    other = make_mailbox(db_session)
    save_refresh_token(db_session, other.id, "other-refresh", "Mail.Send")
    db_session.flush()
    first = fetch(mailbox_id, FakeMicrosoft(grant("access-A")), factory)
    second = fetch(other.id, FakeMicrosoft(grant("access-B")), factory)
    assert (first, second) == ("access-A", "access-B")


def test_forget_access_token_drops_the_cached_entry(
    mailbox_id: uuid.UUID, factory: Callable[[], Session]
) -> None:
    """After forget_access_token (disconnect or revoke) the next call refreshes again."""
    microsoft = FakeMicrosoft(grant("access-1"), grant("access-2"))
    fetch(mailbox_id, microsoft, factory)
    graph_tokens.forget_access_token(mailbox_id)
    assert fetch(mailbox_id, microsoft, factory) == "access-2"


def test_client_for_mailbox_authenticates_and_retries_a_401_with_a_forced_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The client built for a mailbox asks graph_tokens for a token, forcing a refresh on a 401."""
    flags: list[bool] = []

    def fake_access_token(mailbox_id: uuid.UUID, *, force_refresh: bool = False) -> str:
        flags.append(force_refresh)
        return "access-2" if force_refresh else "access-1"

    monkeypatch.setattr(graph_tokens, "get_access_token", fake_access_token)
    answers = iter([httpx.Response(401), httpx.Response(202)])
    http = httpx.Client(transport=httpx.MockTransport(lambda request: next(answers)))
    client_for_mailbox(uuid.uuid4(), http=http).send_draft("AAMkDraft=")
    assert flags == [False, True]


def test_no_token_appears_in_logs_or_repr(
    mailbox_id: uuid.UUID, factory: Callable[[], Session], caplog: pytest.LogCaptureFixture
) -> None:
    """Neither refresh token, access token nor the grant's repr show up in any output."""
    with caplog.at_level(logging.DEBUG):
        token = fetch(mailbox_id, FakeMicrosoft(grant("access-secret", rotated=ROTATED)), factory)
    shown = repr(grant("access-secret", rotated=ROTATED)) + repr(graph_tokens._cache)
    assert token == "access-secret"
    for secret in ("access-secret", ROTATED, STORED):
        assert secret not in caplog.text
        assert secret not in shown
    assert caplog.records == []
