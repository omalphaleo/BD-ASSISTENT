"""Fernet encryption of Microsoft secrets with a versioned key (M7-A1, T-470, T-473).

Needed so a refresh token or PKCE verifier is never stored in clear text and the key can be
rotated without every user reconnecting Outlook. `token_store` (refresh tokens) and the OAuth
flow (M7-A2, PKCE verifier) call encrypt()/decrypt() and never touch the cryptography library.
The keys come only from settings (environment); nothing here logs, prints or returns a key.
"""

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

__all__ = ["TokenCryptoError", "current_key_version", "decrypt", "encrypt"]


class TokenCryptoError(Exception):
    """Encryption or decryption failed. The message never contains a key, token or ciphertext."""


def _fernets() -> dict[int, Fernet]:
    """Map each usable key version to its Fernet: the current key and, if set, the previous one.

    The previous key is version minus 1 (config validates that pairing), which is how a value
    written before a rotation stays readable until `token_store.reencrypt_all` rewrites it.

    Raises:
        TokenCryptoError: If MAIL_TOKEN_ENCRYPTION_KEY is not configured (mock mode needs none,
            so the error appears only when something tries to protect a secret).
    """
    settings = get_settings()
    if settings.mail_token_encryption_key is None:
        raise TokenCryptoError("MAIL_TOKEN_ENCRYPTION_KEY is not configured")
    version = settings.mail_token_encryption_key_version
    keys = {version: Fernet(settings.mail_token_encryption_key.get_secret_value())}
    previous = settings.mail_token_encryption_key_previous
    if previous is not None:
        keys[version - 1] = Fernet(previous.get_secret_value())
    return keys


def current_key_version() -> int:
    """Version number of the key that encrypt() uses now.

    Raises:
        TokenCryptoError: If no encryption key is configured.
    """
    _fernets()  # fails with the standard message when the key is missing
    return get_settings().mail_token_encryption_key_version


def encrypt(plaintext: str) -> tuple[bytes, int]:
    """Encrypt a secret with the current key.

    Args:
        plaintext: The secret (refresh token or PKCE verifier).

    Returns:
        The ciphertext bytes and the key version to store beside them.

    Raises:
        TokenCryptoError: If no encryption key is configured.
    """
    version = current_key_version()
    return _fernets()[version].encrypt(plaintext.encode("utf-8")), version


def decrypt(ciphertext: bytes, key_version: int) -> str:
    """Decrypt a value written under `key_version`.

    Raises:
        TokenCryptoError: If no key is configured, the version has no configured key (it was
            rotated out), or the value was tampered with or encrypted under a different key.
    """
    fernet = _fernets().get(key_version)
    if fernet is None:
        raise TokenCryptoError(f"no encryption key is configured for key version {key_version}")
    try:
        return fernet.decrypt(ciphertext).decode("utf-8")
    except InvalidToken:
        # `from None`: the original error adds nothing and must not carry ciphertext details.
        raise TokenCryptoError("value could not be decrypted (wrong key or tampered)") from None
