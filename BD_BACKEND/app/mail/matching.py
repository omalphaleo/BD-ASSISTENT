"""Match one inbound candidate to the app-sent thread it answers (M6-A2).

Needed because only replies in a thread the app started are kept (D-016, plan rule 13): the
inbound pipeline asks `find_thread_for` first and drops the mail when it returns None. It only
reads, never writes and never commits. Used by `mail/inbound.py`.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.mail.models import InboundMessage, MailThread
from app.mail.reply_contracts import InboundCandidate


def _parse_uuid(value: str) -> uuid.UUID | None:
    """The UUID the text spells, or None when it is not one (a Graph conversation id)."""
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _by_conversation_id(db: Session, candidate: InboundCandidate) -> MailThread | None:
    """Match the conversation id: Graph's stored id first, then the mock's thread id.

    In mock mode `mail_threads.conversation_id` stays empty and the simulated candidate carries
    the thread's own id (`threads.conversation_id_of`), so a UUID is also tried against the
    thread id (M6-A2 decision 1). Both are limited to the candidate's mailbox (decision 2).
    """
    conversation_id = candidate.conversation_id
    if not conversation_id:
        return None
    thread = db.scalars(
        select(MailThread).where(
            MailThread.mailbox_id == candidate.mailbox_id,
            MailThread.conversation_id == conversation_id,
        )
    ).first()
    if thread is not None:
        return thread
    thread_id = _parse_uuid(conversation_id)
    if thread_id is None:
        return None
    return db.scalars(
        select(MailThread).where(
            MailThread.mailbox_id == candidate.mailbox_id, MailThread.id == thread_id
        )
    ).first()


def _referenced_ids(candidate: InboundCandidate) -> list[str]:
    """The Message-IDs the reply points at: In-Reply-To first, then References, no repeats."""
    ids: Iterable[str] = (
        [candidate.in_reply_to, *candidate.references]
        if candidate.in_reply_to
        else candidate.references
    )
    return list(dict.fromkeys(item for item in ids if item))


def _by_message_ids(db: Session, candidate: InboundCandidate) -> MailThread | None:
    """Match In-Reply-To / References against sent ids, then against stored inbound ids.

    The second lookup (M6-A2 decision 3) catches a prospect answering their own earlier reply,
    whose id the thread's sent-id list never holds.
    """
    referenced = _referenced_ids(candidate)
    if not referenced:
        return None
    sent = db.scalars(
        select(MailThread).where(
            MailThread.mailbox_id == candidate.mailbox_id,
            or_(*(MailThread.internet_message_ids.contains([item]) for item in referenced)),
        )
    ).first()
    if sent is not None:
        return sent
    return db.scalars(
        select(MailThread)
        .join(InboundMessage, InboundMessage.thread_id == MailThread.id)
        .where(
            MailThread.mailbox_id == candidate.mailbox_id,
            InboundMessage.mailbox_id == candidate.mailbox_id,
            InboundMessage.internet_message_id.in_(referenced),
        )
    ).first()


def _by_match_token(db: Session, candidate: InboundCandidate) -> MailThread | None:
    """Match the X-Alphaleo-Match header value, the last-resort signal (token is unique)."""
    if not candidate.match_token:
        return None
    return db.scalars(
        select(MailThread).where(
            MailThread.mailbox_id == candidate.mailbox_id,
            MailThread.match_token == candidate.match_token,
        )
    ).first()


def find_thread_for(db: Session, candidate: InboundCandidate) -> MailThread | None:
    """The thread this candidate answers, or None when it belongs to no app-sent thread.

    Signals are tried in a fixed order and the first hit wins: conversation id, then
    In-Reply-To / References, then the match token (D-016). A thread of another mailbox never
    matches (M6-A2 decision 2).
    """
    for lookup in (_by_conversation_id, _by_message_ids, _by_match_token):
        thread = lookup(db, candidate)
        if thread is not None:
            return thread
    return None
