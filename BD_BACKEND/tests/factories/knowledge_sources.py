"""Test factories for knowledge sources, chunks and proof-point candidates (T-607, T-611).

Needed so the review and retire tests build a source with a chunk and candidates in a few lines
and override only what a test is about. Every row is synthetic ("Acme Test Co"). Lives in its own
file so it never collides with the other content factories.
"""

import hashlib

from sqlalchemy.orm import Session

from app.content.knowledge_filters import candidate_hash
from app.content.models import (
    AutoRejectReason,
    CandidateReviewState,
    CandidateVerdict,
    KnowledgeCandidate,
    KnowledgeChunk,
    KnowledgePageState,
    KnowledgeSource,
    KnowledgeSourcePage,
    KnowledgeSourceStatus,
    KnowledgeSourceType,
)
from factories.common import next_number, persist

CHUNK_TEXT = (
    "Acme Test Co reduced onboarding time by 40% for 1,200 users in 2023 and is ISO 27001 "
    "certified. The team delivered the Orion Retail migration in 12 weeks."
)


def make_source(session: Session, **overrides: object) -> KnowledgeSource:
    """Insert a ready pasted-text source with a unique content hash."""
    number = next_number()
    fields: dict[str, object] = {
        "source_type": KnowledgeSourceType.TEXT,
        "name": f"Source {number}",
        "content_hash": hashlib.sha256(f"source-{number}".encode()).hexdigest(),
        "size_bytes": 100,
        "text_body": f"Synthetic text {number}.",
        "status": KnowledgeSourceStatus.READY,
    }
    return persist(session, KnowledgeSource(**{**fields, **overrides}))


def make_chunk(session: Session, source: KnowledgeSource, **overrides: object) -> KnowledgeChunk:
    """Insert a proof-worthy chunk of the source (the next free chunk index)."""
    fields: dict[str, object] = {
        "source_id": source.id,
        "chunk_index": next_number(),
        "text": CHUNK_TEXT,
        "location": "Results",
        "content_hash": hashlib.sha256(CHUNK_TEXT.encode()).hexdigest(),
        "proof_worthy": True,
    }
    return persist(session, KnowledgeChunk(**{**fields, **overrides}))


def make_candidate(
    session: Session,
    *,
    source: KnowledgeSource | None = None,
    chunk: KnowledgeChunk | None = None,
    **overrides: object,
) -> KnowledgeCandidate:
    """Insert a candidate that survived the filters (pending review); pass fields to change it.

    A hidden one is made with verdict=CandidateVerdict.AUTO_REJECTED and an auto_reason.
    """
    source = source or make_source(session)
    chunk = chunk or make_chunk(session, source)
    number = next_number()
    text = overrides.pop("text", f"Acme Test Co reduced onboarding time by 40% for case {number}.")
    assert isinstance(text, str)
    fields: dict[str, object] = {
        "source_id": source.id,
        "chunk_id": chunk.id,
        "text": text,
        "content_hash": candidate_hash(text),
        "verdict": CandidateVerdict.PENDING,
        "review_state": CandidateReviewState.PENDING,
    }
    row = KnowledgeCandidate(**{**fields, **overrides})
    if row.verdict is CandidateVerdict.AUTO_REJECTED and row.auto_reason is None:
        row.auto_reason = AutoRejectReason.TOO_VAGUE
    return persist(session, row)


def make_page(
    session: Session, source: KnowledgeSource, **overrides: object
) -> KnowledgeSourcePage:
    """Insert a page of a website source that was read and analysed (state ok); override freely."""
    number = next_number()
    page_hash = hashlib.sha256(f"page-{number}".encode()).hexdigest()
    fields: dict[str, object] = {
        "source_id": source.id,
        "url": f"https://alphaleo.tech/page-{number}",
        "content_hash": page_hash,
        "analysed_hash": page_hash,
        "http_status": 200,
        "state": KnowledgePageState.OK,
    }
    return persist(session, KnowledgeSourcePage(**{**fields, **overrides}))
