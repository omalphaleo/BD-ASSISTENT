"""Password hashing and verification with Argon2id, plus temporary-password generation.

Needed so no plaintext password is ever stored; user creation, the login flow and the A7
onboarding flow call these functions and never touch the hashing library directly.
generate_temp_password() makes the one-time password an admin-created user receives by email
(A7); the plain value exists only in memory for that email and is never stored or logged.
No sessions or routes live here. Passwords and hashes must never be logged or printed.
"""

import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# We rely on the library defaults (Argon2id, RFC 9106 low-memory profile) and may raise
# the cost parameters later; password_needs_rehash() lets old hashes upgrade on login.
_hasher = PasswordHasher()

# How long an admin-issued temporary password works (A7 decision D7: a code constant, not an
# environment setting). Added to core.clock.now() when an invite is created or resent.
TEMP_PASSWORD_LIFETIME_HOURS = 48
# 16 characters: above the plan's 14 minimum and above the 12-character policy minimum.
TEMP_PASSWORD_LENGTH = 16
# Letters and digits that cannot be mistaken for each other when read from an email
# (no I, l, 1, O, 0, o) and symbols that survive copy-paste and plain-text email.
_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_LOWER = "abcdefghijkmnpqrstuvwxyz"
_DIGITS = "23456789"
_SYMBOLS = "!#$%*+-=?@"
_TEMP_PASSWORD_ALPHABET = _UPPER + _LOWER + _DIGITS + _SYMBOLS


def generate_temp_password() -> str:
    """Return a random temporary password with upper, lower, digit and symbol characters.

    Uses the `secrets` module (cryptographically secure). One character of each class is
    guaranteed so the result always looks like a "strong" password, then the rest is drawn from
    the full alphabet and the whole string is shuffled so the guaranteed ones are not predictable
    in position. The caller must pass the value only to the invite email and to hash_password().
    """
    characters = [secrets.choice(group) for group in (_UPPER, _LOWER, _DIGITS, _SYMBOLS)]
    characters += [
        secrets.choice(_TEMP_PASSWORD_ALPHABET)
        for _ in range(TEMP_PASSWORD_LENGTH - len(characters))
    ]
    # SystemRandom shuffle: the stdlib `random` shuffle is not cryptographically secure.
    secrets.SystemRandom().shuffle(characters)
    return "".join(characters)


def hash_password(plain_password: str) -> str:
    """Return the Argon2id hash string (salt and parameters included) for a password.

    Raises:
        ValueError: if the password is empty.
    """
    if not plain_password:
        raise ValueError("Password must not be empty.")
    return _hasher.hash(plain_password)


def verify_password(password_hash: str, plain_password: str) -> bool:
    """Return True if the password matches the hash.

    Returns False for a wrong password and for a malformed, unrecognised or empty hash.
    """
    try:
        return _hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        # Every failure collapses to False so callers (login) cannot tell a wrong password
        # from a corrupt stored hash, and no library exception text can leak.
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Return True if the hash was made with weaker parameters than the current ones.

    A malformed hash raises InvalidHashError, so call this only after a successful
    verify_password().
    """
    return _hasher.check_needs_rehash(password_hash)
