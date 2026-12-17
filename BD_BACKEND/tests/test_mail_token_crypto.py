"""Tests for mail/token_crypto.py: versioned Fernet encryption of Microsoft secrets (M7-A1).

Needed because a wrong or leaky encryption layer would expose every connected mailbox. Covers
round trip, wrong key, tampering, key rotation and the missing-key error. Keys are generated per
run and are never real; no database or network is used.
"""

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.config import Settings
from app.mail import token_crypto
from app.mail.token_crypto import TokenCryptoError, current_key_version, decrypt, encrypt

SECRET = "refresh-token-synthetic-123"


def new_key() -> SecretStr:
    """A throwaway Fernet key."""
    return SecretStr(Fernet.generate_key().decode())


def use_keys(
    monkeypatch: pytest.MonkeyPatch,
    key: SecretStr | None,
    *,
    version: int = 1,
    previous: SecretStr | None = None,
) -> None:
    """Make token_crypto read these key settings (stands in for the environment)."""
    settings = Settings.model_construct(
        mail_token_encryption_key=key,
        mail_token_encryption_key_version=version,
        mail_token_encryption_key_previous=previous,
    )
    monkeypatch.setattr(token_crypto, "get_settings", lambda: settings)


def test_round_trip_returns_the_original_and_the_current_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """encrypt then decrypt gives back the secret; the ciphertext does not contain it."""
    use_keys(monkeypatch, new_key(), version=3, previous=new_key())
    ciphertext, version = encrypt(SECRET)
    assert version == 3
    assert SECRET.encode() not in ciphertext
    assert decrypt(ciphertext, version) == SECRET


def test_wrong_key_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A value written under one key cannot be read under another key of the same version."""
    use_keys(monkeypatch, new_key())
    ciphertext, version = encrypt(SECRET)
    use_keys(monkeypatch, new_key())
    with pytest.raises(TokenCryptoError):
        decrypt(ciphertext, version)


def test_tampered_value_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Changing one byte of the ciphertext makes decrypt raise instead of returning garbage."""
    use_keys(monkeypatch, new_key())
    ciphertext, version = encrypt(SECRET)
    tampered = ciphertext[:-1] + (b"A" if ciphertext[-1:] != b"A" else b"B")
    with pytest.raises(TokenCryptoError):
        decrypt(tampered, version)


def test_unknown_key_version_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A version with no configured key (rotated out) raises a typed error naming the version."""
    use_keys(monkeypatch, new_key())
    ciphertext, _ = encrypt(SECRET)
    with pytest.raises(TokenCryptoError, match="key version 7"):
        decrypt(ciphertext, 7)


def test_previous_key_still_reads_values_written_before_rotation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After rotation (version 2 + previous key) an old version-1 value decrypts; new use v2."""
    old = new_key()
    use_keys(monkeypatch, old)
    old_ciphertext, old_version = encrypt(SECRET)
    use_keys(monkeypatch, new_key(), version=2, previous=old)
    assert old_version == 1
    assert decrypt(old_ciphertext, 1) == SECRET
    assert current_key_version() == 2
    assert encrypt(SECRET)[1] == 2


def test_after_previous_key_is_removed_old_values_are_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dropping PREVIOUS before re-encrypting makes version-1 values undecryptable."""
    use_keys(monkeypatch, new_key())
    ciphertext, _ = encrypt(SECRET)
    use_keys(monkeypatch, new_key(), version=2)
    with pytest.raises(TokenCryptoError):
        decrypt(ciphertext, 1)


def test_missing_key_raises_without_echoing_anything(monkeypatch: pytest.MonkeyPatch) -> None:
    """No key configured: encrypt and decrypt raise TokenCryptoError, nothing is stored clear."""
    use_keys(monkeypatch, None)
    with pytest.raises(TokenCryptoError, match="MAIL_TOKEN_ENCRYPTION_KEY"):
        encrypt(SECRET)
    with pytest.raises(TokenCryptoError):
        decrypt(b"x", 1)
    with pytest.raises(TokenCryptoError):
        current_key_version()


def test_error_messages_never_contain_the_secret_or_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed decrypt reports no plaintext, ciphertext or key material."""
    key = new_key()
    use_keys(monkeypatch, key)
    ciphertext, version = encrypt(SECRET)
    with pytest.raises(TokenCryptoError) as caught:
        decrypt(ciphertext[:-2] + b"zz", version)
    text = str(caught.value) + repr(caught.value)
    assert SECRET not in text
    assert key.get_secret_value() not in text
    assert ciphertext.decode() not in text
