"""Single-use OAuth `state` and PKCE verifier for the Microsoft connect flow (M7-A2).

Needed so the callback can prove a Microsoft sign-in was started by this user, in this session,
exactly once, and so the PKCE code verifier is never stored in clear text. The connect service
(M7-A7) calls create_state() when a user clicks "Connect Outlook" and consume_state() when
Microsoft sends them back; `oauth.py` builds the URL and finishes the sign-in.
Only the SHA-256 hash of the state is stored. Nothing here commits, audits or logs a value.
"""

import base64
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.core.clock import now
from app.mail.models import OAuthState
from app.mail.token_crypto import TokenCryptoError, decrypt, encrypt

__all__ = [
    "STATE_LIFETIME",
    "OAuthFlowError",
    "PendingSignIn",
    "consume_state",
    "create_state",
]

# How long a started sign-in stays valid (T-477 decision 3): long enough for a slow login or a
# multi-factor prompt, short enough that a leaked state is useless soon after.
STATE_LIFETIME: Final = timedelta(minutes=10)

# Bytes of randomness: 32 gives a 43-character state; 64 gives an 86-character PKCE verifier,
# inside the 43 to 128 characters RFC 7636 allows.
_STATE_BYTES: Final = 32
_VERIFIER_BYTES: Final = 64

# The key version is stored in front of the ciphertext because `oauth_states` has no column for
# it and an applied migration is never edited (T-477 decision 1). Fernet output is url-safe
# base64, so it never contains the separator.
_VERSION_SEPARATOR: Final = b":"


class OAuthFlowError(Exception):
    """A failed step of the Microsoft connect flow, with a stable reason the API can show.

    The message is only the reason; it never contains a code, token, secret or response body.

    Attributes:
        reason: A short machine-readable reason, one of `state_invalid`, `state_reused`,
            `state_expired`, `consent_denied`, `code_rejected`, `microsoft_unavailable`,
            `scope_mismatch` or `no_mailbox`.
        retryable: Whether starting the flow again can succeed without anyone fixing something.
    """

    def __init__(self, reason: str, *, retryable: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


@dataclass(frozen=True)
class PendingSignIn:
    """What the connect service needs to send the user to Microsoft.

    Attributes:
        state: The raw state value for the authorize URL. Only its hash is stored.
        code_challenge: The S256 PKCE challenge for the authorize URL. The verifier itself stays
            encrypted in the database until the callback consumes the state.
    """

    state: str
    code_challenge: str


def _hash_state(state: str) -> str:
    """Hex SHA-256 of a state value: the only form that is stored or looked up."""
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def _challenge_for(verifier: str) -> str:
    """The S256 PKCE challenge: base64url (no padding) of the SHA-256 of the verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _seal_verifier(verifier: str) -> bytes:
    """Encrypt a verifier and prefix the key version so decrypt() knows which key to use."""
    ciphertext, key_version = encrypt(verifier)
    return str(key_version).encode("ascii") + _VERSION_SEPARATOR + ciphertext


def _open_verifier(sealed: bytes) -> str:
    """Decrypt a verifier written by _seal_verifier.

    Raises:
        TokenCryptoError: If the value is malformed, its key was rotated out or it was tampered.
    """
    version_text, separator, ciphertext = bytes(sealed).partition(_VERSION_SEPARATOR)
    if not separator or not version_text.isdigit():
        raise TokenCryptoError("stored verifier has no key version")
    return decrypt(ciphertext, int(version_text))


def create_state(db: Session, *, user_id: uuid.UUID, session_id: uuid.UUID) -> PendingSignIn:
    """Start a sign-in: store a fresh single-use state and the encrypted PKCE verifier.

    Also deletes this user's expired or already used rows, which is the only cleanup the table
    gets (T-477 decision 3): a few Reps and Admins connect rarely, so no scheduled job is needed.

    Args:
        db: Session; the caller commits.
        user_id: The signed-in user starting the flow.
        session_id: The user's current login session; the callback must come from the same one.

    Returns:
        The raw state and the PKCE challenge for the authorize URL.

    Raises:
        TokenCryptoError: If no encryption key is configured.
    """
    moment = now()
    db.execute(
        delete(OAuthState).where(
            OAuthState.user_id == user_id,
            or_(OAuthState.expires_at <= moment, OAuthState.used_at.is_not(None)),
        )
    )
    state = secrets.token_urlsafe(_STATE_BYTES)
    verifier = secrets.token_urlsafe(_VERIFIER_BYTES)
    db.add(
        OAuthState(
            state_hash=_hash_state(state),
            user_id=user_id,
            session_id=session_id,
            encrypted_code_verifier=_seal_verifier(verifier),
            created_at=moment,
            expires_at=moment + STATE_LIFETIME,
        )
    )
    db.flush()
    return PendingSignIn(state=state, code_challenge=_challenge_for(verifier))


def consume_state(db: Session, *, state: str, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
    """Use a returned state once and give back the PKCE verifier it protects.

    The row is locked while it is checked, so two simultaneous callbacks cannot both succeed.
    A state that belongs to another user or session is reported as unknown, so the reason never
    confirms that someone else's state exists. The caller owns the transaction: if it rolls back
    after a failed Microsoft call, the state becomes usable again until it expires, which is
    harmless because Microsoft accepts each authorization code only once.

    Args:
        db: Session; the caller commits.
        state: The raw state Microsoft sent back.
        user_id: The signed-in user who sent the callback.
        session_id: Their current login session.

    Returns:
        The PKCE code verifier, to send with the code exchange.

    Raises:
        OAuthFlowError: `state_invalid` (unknown, another user or session, or unreadable verifier),
            `state_reused` (already consumed) or `state_expired`.
    """
    row = db.scalar(
        select(OAuthState).where(OAuthState.state_hash == _hash_state(state)).with_for_update()
    )
    if row is None or row.user_id != user_id or row.session_id != session_id:
        raise OAuthFlowError("state_invalid")
    if row.used_at is not None:
        raise OAuthFlowError("state_reused")
    moment = now()
    if row.expires_at <= moment:
        raise OAuthFlowError("state_expired")
    try:
        verifier = _open_verifier(row.encrypted_code_verifier)
    except TokenCryptoError:
        # A key rotated out mid-sign-in or a damaged value: the user simply starts again.
        raise OAuthFlowError("state_invalid") from None
    row.used_at = moment
    db.flush()
    return verifier
