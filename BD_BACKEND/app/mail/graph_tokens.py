"""Turns a mailbox's stored refresh token into an in-memory access token (M7-A3).

Needed so the Graph client can call Microsoft without ever seeing a refresh token:
`get_access_token` loads and decrypts the stored token, refreshes through
`graph_client.request_access_token`, caches the short-lived access token in this process only
(T-470) and saves a rotated refresh token.
This file does no HTTP itself, so the network guard stays at two files (T-497 decision 1).
No token is logged or put into an error.
"""

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import now
from app.db import get_engine
from app.mail.connection_contracts import GRAPH_SCOPES, GraphAuthError
from app.mail.graph_client import GraphClient, HttpClient, TokenGrant, request_access_token
from app.mail.token_crypto import TokenCryptoError
from app.mail.token_store import load_refresh_token, save_refresh_token

__all__ = ["EXPIRY_MARGIN", "client_for_mailbox", "forget_access_token", "get_access_token"]

# Refresh this long before Microsoft's stated expiry so a token never dies mid-request.
EXPIRY_MARGIN: Final = timedelta(seconds=60)

SessionFactory = Callable[[], Session]
RefreshFunction = Callable[[str], TokenGrant]


@dataclass
class _CachedToken:
    """One cached access token. repr=False keeps it out of any printed state."""

    access_token: str = field(repr=False)
    expires_at: datetime


# In-process only (T-497 decision 6a): each worker process refreshes for itself, which costs a
# few extra token calls and keeps access tokens out of the database.
_cache: dict[uuid.UUID, _CachedToken] = {}
_mailbox_locks: dict[uuid.UUID, threading.Lock] = {}
_registry_lock = threading.Lock()


def _lock_for(mailbox_id: uuid.UUID) -> threading.Lock:
    """The lock that serialises refreshes of one mailbox (two threads must not refresh twice)."""
    with _registry_lock:
        return _mailbox_locks.setdefault(mailbox_id, threading.Lock())


def _default_session_factory() -> Session:
    """A short-lived session on the app database (used only when the caller gives none)."""
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


def forget_access_token(mailbox_id: uuid.UUID) -> None:
    """Drop a mailbox's cached access token (after a 401, a disconnect or a revoke)."""
    with _registry_lock:
        _cache.pop(mailbox_id, None)


def _load_stored_token(mailbox_id: uuid.UUID, session_factory: SessionFactory) -> str:
    """The decrypted refresh token of a mailbox.

    Raises:
        GraphAuthError: `reconnect_needed` if the mailbox has no token (never connected or
            revoked) or it cannot be decrypted (key rotated out or value damaged). The owner must
            reconnect (T-497 decision 5); nothing here records that.
    """
    with session_factory() as session:
        try:
            token = load_refresh_token(session, mailbox_id)
        except TokenCryptoError:
            raise GraphAuthError() from None
    if token is None:
        raise GraphAuthError()
    return token


def _save_rotated_token(
    mailbox_id: uuid.UUID, grant: TokenGrant, session_factory: SessionFactory
) -> None:
    """Store a refresh token Microsoft rotated, committed in its own short transaction.

    Committed here, not by the caller (T-497 decision 6b): Microsoft may already have retired the
    old token, so a rollback in the caller's later work must not lose the new one. Two workers
    refreshing at once is a known limit: each gets a valid token and the last save wins.
    """
    assert grant.refresh_token is not None  # checked by the caller
    with session_factory() as session:
        save_refresh_token(
            session, mailbox_id, grant.refresh_token, grant.scope or " ".join(GRAPH_SCOPES)
        )
        session.commit()


def get_access_token(
    mailbox_id: uuid.UUID,
    *,
    force_refresh: bool = False,
    refresh: RefreshFunction = request_access_token,
    session_factory: SessionFactory = _default_session_factory,
) -> str:
    """A valid access token for a mailbox, from the cache or freshly refreshed.

    Args:
        mailbox_id: The mailbox whose stored refresh token is used.
        force_refresh: Ignore the cache (the client sets this after a 401).
        refresh: Performs the token-endpoint call; tests pass a fake.
        session_factory: Builds the short sessions used to read and save the refresh token;
            tests pass one bound to the test database.

    Returns:
        The access token. Never log it.

    Raises:
        GraphAuthError: The mailbox has no usable refresh token, or Microsoft refused it
            (revoked or expired grant): the owner must reconnect.
        GraphPermanentError: Microsoft rejected the refresh for a reason the user cannot fix.
        GraphThrottledError: Microsoft answered 429.
        GraphTransientError: Network fault, timeout, 5xx or malformed answer.
    """
    with _lock_for(mailbox_id):
        cached = _cache.get(mailbox_id)
        if not force_refresh and cached is not None and now() < cached.expires_at - EXPIRY_MARGIN:
            return cached.access_token
        stored = _load_stored_token(mailbox_id, session_factory)
        try:
            grant = refresh(stored)
        except GraphAuthError:
            forget_access_token(mailbox_id)  # a refused grant must not leave a usable cache
            raise
        if grant.refresh_token and grant.refresh_token != stored:
            _save_rotated_token(mailbox_id, grant, session_factory)
        with _registry_lock:
            _cache[mailbox_id] = _CachedToken(
                access_token=grant.access_token,
                expires_at=now() + timedelta(seconds=grant.expires_in_seconds),
            )
        return grant.access_token


def client_for_mailbox(mailbox_id: uuid.UUID, *, http: HttpClient | None = None) -> GraphClient:
    """A GraphClient that authenticates as this mailbox (what the sender and source will use).

    Args:
        mailbox_id: The mailbox to act as.
        http: An HTTP client to use instead of a short-lived one per call (tests).
    """

    def provide(*, force_refresh: bool = False) -> str:
        return get_access_token(mailbox_id, force_refresh=force_refresh)

    return GraphClient(provide, http=http)
