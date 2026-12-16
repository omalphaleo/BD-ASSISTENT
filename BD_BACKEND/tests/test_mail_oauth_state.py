"""Tests for mail/oauth_state.py: the single-use OAuth state and encrypted PKCE verifier (M7-A2).

Needed to prove a sign-in state works exactly once, only for the user and session that started
it, expires, is stored only as a hash, keeps the PKCE verifier encrypted (and readable after a
key rotation), and that old rows are cleaned up. Runs on the real test PostgreSQL; keys are
synthetic and no Microsoft call is made.
"""

import base64
import hashlib
import uuid
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from factories.core import make_user, make_user_session
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.clock import now
from app.core.models import User
from app.mail import oauth_state, token_crypto
from app.mail.models import OAuthState
from app.mail.oauth_state import (
    STATE_LIFETIME,
    OAuthFlowError,
    consume_state,
    create_state,
)


def use_keys(
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    *,
    version: int = 1,
    previous: str | None = None,
) -> None:
    """Make token_crypto read these key settings (stands in for the environment)."""
    settings = Settings.model_construct(
        mail_token_encryption_key=SecretStr(key),
        mail_token_encryption_key_version=version,
        mail_token_encryption_key_previous=SecretStr(previous) if previous else None,
    )
    monkeypatch.setattr(token_crypto, "get_settings", lambda: settings)


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> str:
    """Configure a fresh version-1 key and return it."""
    value = Fernet.generate_key().decode()
    use_keys(monkeypatch, value)
    return value


def start(db: Session) -> tuple[oauth_state.PendingSignIn, uuid.UUID, uuid.UUID]:
    """Create a user, a login session and a pending sign-in; return it with both ids."""
    user = make_user(db)
    session = make_user_session(db, user=user)
    pending = create_state(db, user_id=user.id, session_id=session.id)
    return pending, user.id, session.id


def test_consume_returns_the_verifier_that_matches_the_challenge(
    db_session: Session, key: str
) -> None:
    """Round trip: the verifier given back hashes (S256) to the challenge sent to Microsoft."""
    pending, user_id, session_id = start(db_session)
    verifier = consume_state(
        db_session, state=pending.state, user_id=user_id, session_id=session_id
    )
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    assert pending.code_challenge == expected
    assert 43 <= len(verifier) <= 128  # RFC 7636 verifier length


def test_state_is_stored_only_as_a_hash_and_verifier_only_encrypted(
    db_session: Session, key: str
) -> None:
    """The row holds the SHA-256 of the state and a versioned ciphertext, never the raw values."""
    pending, user_id, session_id = start(db_session)
    row = db_session.scalar(select(OAuthState))
    assert row is not None
    assert row.state_hash == hashlib.sha256(pending.state.encode()).hexdigest()
    verifier = consume_state(
        db_session, state=pending.state, user_id=user_id, session_id=session_id
    )
    stored = bytes(row.encrypted_code_verifier)
    assert verifier.encode() not in stored
    assert stored.startswith(b"1:")  # key version prefix (T-477 decision 1)
    assert row.expires_at - row.created_at == STATE_LIFETIME


def test_a_second_use_of_the_same_state_is_refused(db_session: Session, key: str) -> None:
    """Replay: consuming a state twice raises state_reused the second time."""
    pending, user_id, session_id = start(db_session)
    consume_state(db_session, state=pending.state, user_id=user_id, session_id=session_id)
    with pytest.raises(OAuthFlowError) as raised:
        consume_state(db_session, state=pending.state, user_id=user_id, session_id=session_id)
    assert raised.value.reason == "state_reused"


def test_an_expired_state_is_refused(
    db_session: Session, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the 10 minute lifetime the callback fails with state_expired."""
    pending, user_id, session_id = start(db_session)
    later = now() + STATE_LIFETIME + timedelta(seconds=1)
    monkeypatch.setattr(oauth_state, "now", lambda: later)
    with pytest.raises(OAuthFlowError) as raised:
        consume_state(db_session, state=pending.state, user_id=user_id, session_id=session_id)
    assert raised.value.reason == "state_expired"


def test_a_state_just_inside_its_lifetime_still_works(
    db_session: Session, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Boundary: one second before expiry the state is still accepted."""
    pending, user_id, session_id = start(db_session)
    almost = now() + STATE_LIFETIME - timedelta(seconds=1)
    monkeypatch.setattr(oauth_state, "now", lambda: almost)
    assert consume_state(db_session, state=pending.state, user_id=user_id, session_id=session_id)


def test_another_user_cannot_use_the_state(db_session: Session, key: str) -> None:
    """Wrong user: a different signed-in user gets state_invalid and the row stays unused."""
    pending, _, session_id = start(db_session)
    other = make_user(db_session)
    with pytest.raises(OAuthFlowError) as raised:
        consume_state(db_session, state=pending.state, user_id=other.id, session_id=session_id)
    assert raised.value.reason == "state_invalid"
    row = db_session.scalar(select(OAuthState))
    assert row is not None and row.used_at is None


def test_another_session_of_the_same_user_cannot_use_the_state(
    db_session: Session, key: str
) -> None:
    """Session binding: the same user on a different login session gets state_invalid."""
    pending, user_id, _ = start(db_session)
    owner = db_session.get(User, user_id)
    assert owner is not None
    other_session = make_user_session(db_session, user=owner)
    with pytest.raises(OAuthFlowError) as raised:
        consume_state(db_session, state=pending.state, user_id=user_id, session_id=other_session.id)
    assert raised.value.reason == "state_invalid"


def test_an_unknown_state_is_refused(db_session: Session, key: str) -> None:
    """Forged state: a value we never issued gets state_invalid."""
    _, user_id, session_id = start(db_session)
    with pytest.raises(OAuthFlowError) as raised:
        consume_state(db_session, state="forged", user_id=user_id, session_id=session_id)
    assert raised.value.reason == "state_invalid"


def test_each_sign_in_gets_a_different_state_and_verifier(db_session: Session, key: str) -> None:
    """Two sign-ins never share a state or a challenge (they are random)."""
    first, user_id, session_id = start(db_session)
    second = create_state(db_session, user_id=user_id, session_id=session_id)
    assert first.state != second.state
    assert first.code_challenge != second.code_challenge


def test_starting_a_sign_in_deletes_that_users_expired_and_used_rows(
    db_session: Session, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cleanup (T-477 decision 3): expired and used rows of the user go; live and others stay."""
    first, user_id, session_id = start(db_session)
    used = create_state(db_session, user_id=user_id, session_id=session_id)
    consume_state(db_session, state=used.state, user_id=user_id, session_id=session_id)
    other, _, _ = start(db_session)  # another user's row must survive the cleanup
    later = now() + STATE_LIFETIME + timedelta(minutes=1)
    monkeypatch.setattr(oauth_state, "now", lambda: later)
    fresh = create_state(db_session, user_id=user_id, session_id=session_id)
    hashes = {row.state_hash for row in db_session.scalars(select(OAuthState))}
    sha = lambda value: hashlib.sha256(value.encode()).hexdigest()  # noqa: E731
    assert hashes == {sha(fresh.state), sha(other.state)}
    assert sha(first.state) not in hashes and sha(used.state) not in hashes


def test_a_verifier_written_under_the_previous_key_still_decrypts(
    db_session: Session, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rotation: a sign-in started before the key was rotated can still finish."""
    pending, user_id, session_id = start(db_session)
    new_key = Fernet.generate_key().decode()
    use_keys(monkeypatch, new_key, version=2, previous=key)
    assert consume_state(db_session, state=pending.state, user_id=user_id, session_id=session_id)


def test_an_unreadable_verifier_is_reported_as_an_invalid_state(
    db_session: Session, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old key was dropped mid sign-in: the user gets state_invalid and starts again."""
    pending, user_id, session_id = start(db_session)
    use_keys(monkeypatch, Fernet.generate_key().decode(), version=2)  # no previous key
    with pytest.raises(OAuthFlowError) as raised:
        consume_state(db_session, state=pending.state, user_id=user_id, session_id=session_id)
    assert raised.value.reason == "state_invalid"


def test_the_error_and_the_pending_value_never_contain_the_secrets(
    db_session: Session, key: str
) -> None:
    """repr of the error and of the pending sign-in shows no verifier or key material."""
    pending, user_id, session_id = start(db_session)
    verifier = consume_state(
        db_session, state=pending.state, user_id=user_id, session_id=session_id
    )
    with pytest.raises(OAuthFlowError) as raised:
        consume_state(db_session, state=pending.state, user_id=user_id, session_id=session_id)
    assert verifier not in repr(raised.value) and key not in repr(raised.value)
    assert verifier not in repr(pending)
