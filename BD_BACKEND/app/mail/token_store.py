"""Save, load, delete and re-encrypt the stored Microsoft refresh token of a mailbox (M7-A1).

Needed so the refresh token only ever exists in the database as ciphertext (plan 13, T-470).
The connect flow (M7-A2/A7) saves a token, the Graph client (M7-A3) loads it to get access
tokens, and revoke/disconnect delete it. Functions flush but never commit (the caller owns the
transaction), never audit (callers do) and never log, return or raise the token value.
"""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.mail.connection_contracts import delete_mailbox_token
from app.mail.models import MailboxToken
from app.mail.token_crypto import TokenCryptoError, current_key_version, decrypt, encrypt

__all__ = ["delete_token", "load_refresh_token", "reencrypt_all", "save_refresh_token"]

logger = logging.getLogger(__name__)


def _get_row(db: Session, mailbox_id: uuid.UUID) -> MailboxToken | None:
    """The token row of a mailbox, or None."""
    return db.scalar(select(MailboxToken).where(MailboxToken.mailbox_id == mailbox_id))


def save_refresh_token(db: Session, mailbox_id: uuid.UUID, token: str, scope: str) -> None:
    """Encrypt and store a mailbox's refresh token, replacing any earlier one (one per mailbox).

    Args:
        db: Session; the caller commits.
        mailbox_id: The mailbox the token belongs to.
        token: The plain refresh token. It is encrypted before it reaches the row.
        scope: The scopes Microsoft actually granted, space separated.

    Raises:
        TokenCryptoError: If no encryption key is configured.
    """
    ciphertext, key_version = encrypt(token)
    row = _get_row(db, mailbox_id)
    if row is None:
        row = MailboxToken(mailbox_id=mailbox_id)
        db.add(row)
    row.encrypted_refresh_token = ciphertext
    row.key_version = key_version
    row.scope = scope
    db.flush()


def load_refresh_token(db: Session, mailbox_id: uuid.UUID) -> str | None:
    """The decrypted refresh token of a mailbox, or None if it has none (never connected/revoked).

    Raises:
        TokenCryptoError: If the key is missing or its version was rotated out, or the stored
            value is damaged. Callers treat this as "reconnect needed", never as a crash loop.
    """
    row = _get_row(db, mailbox_id)
    if row is None:
        return None
    return decrypt(row.encrypted_refresh_token, row.key_version)


def delete_token(db: Session, mailbox_id: uuid.UUID) -> bool:
    """Delete a mailbox's stored token (disconnect and revoke). True if a row was removed.

    Delegates to the key-free helper from the M7 contract so there is one implementation.
    """
    return delete_mailbox_token(db, mailbox_id)


def reencrypt_all(db: Session) -> int:
    """Rewrite every token not yet on the current key version, after a key rotation (M7-D7).

    A row that cannot be decrypted is skipped and its mailbox id logged (never the value), so
    one damaged row does not block the rotation; that mailbox must reconnect.

    Returns:
        How many rows were rewritten.

    Raises:
        TokenCryptoError: If no encryption key is configured.
    """
    version = current_key_version()
    rewritten = 0
    for row in db.scalars(select(MailboxToken).where(MailboxToken.key_version != version)):
        try:
            plain = decrypt(row.encrypted_refresh_token, row.key_version)
        except TokenCryptoError:
            logger.warning(
                "token re-encrypt skipped: mailbox_id=%s cannot be decrypted", row.mailbox_id
            )
            continue
        row.encrypted_refresh_token, row.key_version = encrypt(plain)
        rewritten += 1
    db.flush()
    return rewritten
