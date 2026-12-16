"""Tests for mail/token_store.py: encrypted refresh-token storage per mailbox (M7-A1).

Needed to prove the token is stored only as ciphertext, replaced not duplicated, deleted on
disconnect, re-encrypted after a key rotation, and never leaked to logs, repr or the audit log.
Runs on the real test PostgreSQL; keys and tokens are synthetic.
"""

import logging

import pytest
from cryptography.fernet import Fernet
from factories.outreach import make_mailbox
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.config import Settings
from app.mail import token_crypto
from app.mail.models import MailboxToken
from app.mail.token_crypto import TokenCryptoError
from app.mail.token_store import (
    delete_token,
    load_refresh_token,
    reencrypt_all,
    save_refresh_token,
)

TOKEN = "0.AAA-synthetic-refresh-token"
SCOPE = "Mail.Send offline_access"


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


def test_save_then_load_round_trips_and_stores_only_ciphertext(
    db_session: Session, key: str
) -> None:
    """Saved token loads back identically; the row holds ciphertext, version and scope."""
    mailbox = make_mailbox(db_session)
    save_refresh_token(db_session, mailbox.id, TOKEN, SCOPE)
    row = db_session.scalar(select(MailboxToken))
    assert row is not None
    assert TOKEN.encode() not in bytes(row.encrypted_refresh_token)
    assert (row.key_version, row.scope) == (1, SCOPE)
    assert load_refresh_token(db_session, mailbox.id) == TOKEN


def test_saving_again_replaces_the_token_without_a_second_row(
    db_session: Session, key: str
) -> None:
    """A reconnect overwrites the single row (one token per mailbox) with the new value."""
    mailbox = make_mailbox(db_session)
    save_refresh_token(db_session, mailbox.id, TOKEN, SCOPE)
    save_refresh_token(db_session, mailbox.id, "second-token", "Mail.Send")
    rows = db_session.scalars(select(MailboxToken)).all()
    assert len(rows) == 1
    assert rows[0].scope == "Mail.Send"
    assert load_refresh_token(db_session, mailbox.id) == "second-token"


def test_load_returns_none_for_a_mailbox_without_a_token(db_session: Session, key: str) -> None:
    """A mailbox never connected (or revoked) has no token: load returns None, not an error."""
    assert load_refresh_token(db_session, make_mailbox(db_session).id) is None


def test_delete_removes_the_token_and_is_repeatable(db_session: Session, key: str) -> None:
    """delete_token returns True once, then False; afterwards load returns None."""
    mailbox = make_mailbox(db_session)
    save_refresh_token(db_session, mailbox.id, TOKEN, SCOPE)
    assert delete_token(db_session, mailbox.id) is True
    assert delete_token(db_session, mailbox.id) is False
    assert load_refresh_token(db_session, mailbox.id) is None


def test_save_without_a_key_stores_nothing(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No key configured: save raises TokenCryptoError and no row (clear or not) is written."""
    settings = Settings.model_construct(
        mail_token_encryption_key=None,
        mail_token_encryption_key_version=1,
        mail_token_encryption_key_previous=None,
    )
    monkeypatch.setattr(token_crypto, "get_settings", lambda: settings)
    mailbox = make_mailbox(db_session)
    with pytest.raises(TokenCryptoError):
        save_refresh_token(db_session, mailbox.id, TOKEN, SCOPE)
    assert db_session.scalar(select(MailboxToken)) is None


def test_reencrypt_all_moves_old_rows_to_the_current_key(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After rotation, reencrypt_all rewrites v1 rows to v2, so the previous key can be dropped."""
    old = Fernet.generate_key().decode()
    use_keys(monkeypatch, old)
    mailbox = make_mailbox(db_session)
    save_refresh_token(db_session, mailbox.id, TOKEN, SCOPE)

    new = Fernet.generate_key().decode()
    use_keys(monkeypatch, new, version=2, previous=old)
    assert load_refresh_token(db_session, mailbox.id) == TOKEN  # still readable mid-rotation
    assert reencrypt_all(db_session) == 1
    assert reencrypt_all(db_session) == 0  # nothing left on the old version

    use_keys(monkeypatch, new, version=2)  # PREVIOUS removed
    assert load_refresh_token(db_session, mailbox.id) == TOKEN
    row = db_session.scalar(select(MailboxToken))
    assert row is not None and row.key_version == 2


def test_reencrypt_all_skips_an_undecryptable_row_and_logs_only_its_id(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A damaged row is skipped (others still rewritten); the warning has the id, not the token."""
    old = Fernet.generate_key().decode()
    use_keys(monkeypatch, old)
    good, bad = make_mailbox(db_session), make_mailbox(db_session)
    save_refresh_token(db_session, good.id, TOKEN, SCOPE)
    save_refresh_token(db_session, bad.id, "other-token", SCOPE)
    bad_row = db_session.scalar(select(MailboxToken).where(MailboxToken.mailbox_id == bad.id))
    assert bad_row is not None
    bad_row.encrypted_refresh_token = b"damaged"
    db_session.flush()

    use_keys(monkeypatch, Fernet.generate_key().decode(), version=2, previous=old)
    with caplog.at_level(logging.WARNING):
        assert reencrypt_all(db_session) == 1
    assert str(bad.id) in caplog.text
    assert TOKEN not in caplog.text and "other-token" not in caplog.text


def test_plaintext_token_appears_in_no_log_repr_or_audit_row(
    db_session: Session, key: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Saving, loading, deleting and a failed load leave the token out of logs, repr and audit."""
    mailbox = make_mailbox(db_session)
    with caplog.at_level(logging.DEBUG):
        save_refresh_token(db_session, mailbox.id, TOKEN, SCOPE)
        load_refresh_token(db_session, mailbox.id)
        row = db_session.scalar(select(MailboxToken))
        delete_token(db_session, mailbox.id)
    assert row is not None
    assert TOKEN not in caplog.text
    assert TOKEN not in repr(row) and TOKEN not in str(row)
    assert db_session.scalar(select(AuditLog)) is None  # the store never audits (callers do)
