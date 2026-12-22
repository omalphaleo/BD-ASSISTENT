"""Knowledge source service: add a document or pasted text, list, read and retire (T-607).

Needed because company knowledge enters the system here. An admin adds a PDF, DOCX, TXT or MD
file, or pastes text; this service checks it, keeps it, records the source, and queues the
pipeline job by name (content may not import `ai`, where the job lives). Rules kept here: only an
admin writes, every role reads (D-113); the same content added twice while the first is not
retired returns the existing source (a database unique index backs the check); a bad file is
refused before anything is stored; retiring a source retires its undecided candidates and, only
if the admin chooses, the knowledge items already approved from it. T-611 adds website sources:
the start URL is checked (allow-list, address rules, DNS) before anything is queued, the same
start URL is a duplicate, and a manual re-sync re-queues the crawl. Audit rows hold ids, counts,
statuses and (for a website) the host, never document or page text.
"""

import asyncio
import hashlib
import io
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO
from urllib.parse import urlsplit

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.config import Settings
from app.content.knowledge import KnowledgeItemStateError, retire_in_place
from app.content.knowledge_extract import (
    clean_text,
    detect_extension,
    extract_blocks,
    text_to_blocks,
)
from app.content.knowledge_source_schemas import (
    CandidateCounts,
    PageCounts,
    PageListResponse,
    PageResponse,
    SourceListResponse,
    SourceResponse,
    SourceRetireResponse,
    SourceUploadResponse,
)
from app.content.knowledge_urls import Resolver, check_url, resolve_public
from app.content.models import (
    CandidateReviewState,
    CandidateVerdict,
    KnowledgeCandidate,
    KnowledgeItem,
    KnowledgePageState,
    KnowledgeSource,
    KnowledgeSourcePage,
    KnowledgeSourceStatus,
    KnowledgeSourceType,
)
from app.core.clock import now
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.imports.errors import StorageError
from app.imports.storage import FileStorage, new_storage_key
from app.worker import app as worker_app

logger = logging.getLogger(__name__)

AUDIT_OBJECT_TYPE = "knowledge_source"
PASTED_TEXT_LABEL = "pasted text"
MAX_NAME_CHARS = 255
_UNSAFE_NAME_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")

# The task `ai.knowledge_tasks.process_knowledge_source` is registered under. Mirrored here (not
# imported) because content never imports ai; a test fails if the two ever differ.
PROCESS_SOURCE_TASK_NAME = "ai.process_knowledge_source"

# Queues the pipeline job for one source; False means a job for it is already waiting.
SourceQueue = Callable[[uuid.UUID], bool]


class SourceNotFoundError(Exception):
    """No knowledge source has this ID."""


class SourceStateError(Exception):
    """The source's status does not allow the action (retired, or not failed when retrying)."""


class SourceTooLargeError(Exception):
    """The pasted text is longer than KNOWLEDGE_TEXT_MAX_CHARS."""


def source_queueing_lock(source_id: uuid.UUID) -> str:
    """The queueing lock that allows one waiting pipeline job per source."""
    return f"knowledge_source:{source_id}"


async def _defer_source(source_id: uuid.UUID) -> bool:
    """Queue `ai.process_knowledge_source` by name, one waiting job per source.

    Returns:
        True if queued, False if a job for this source is already waiting.
    """
    async with worker_app.open_async():
        try:
            await worker_app.configure_task(
                name=PROCESS_SOURCE_TASK_NAME,
                queueing_lock=source_queueing_lock(source_id),
            ).defer_async(source_id=str(source_id))
        except AlreadyEnqueued:
            return False
    return True


def queue_source_processing(source_id: uuid.UUID) -> bool:
    """Queue the pipeline job from synchronous code (a route handler in a worker thread)."""
    return asyncio.run(_defer_source(source_id))


def _require(actor: User, permission: Permission) -> None:
    """Re-check a capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def clean_source_name(name: str) -> str:
    """Make a client-supplied name safe to store and show: no path, no control characters."""
    base = re.split(r"[\\/]", name)[-1]
    cleaned = _UNSAFE_NAME_CHARACTERS.sub("", base).strip()
    return (cleaned or "upload")[:MAX_NAME_CHARS]


def _counts(db: Session, source_ids: list[uuid.UUID]) -> dict[uuid.UUID, CandidateCounts]:
    """Candidate counts per source from one grouped query."""
    rows = db.execute(
        select(
            KnowledgeCandidate.source_id,
            KnowledgeCandidate.verdict,
            KnowledgeCandidate.review_state,
            func.count(),
        )
        .where(KnowledgeCandidate.source_id.in_(source_ids))
        .group_by(
            KnowledgeCandidate.source_id,
            KnowledgeCandidate.verdict,
            KnowledgeCandidate.review_state,
        )
    ).all()
    tallies: dict[uuid.UUID, dict[str, int]] = {}
    for source_id, verdict, review_state, count in rows:
        tally = tallies.setdefault(
            source_id, {"pending_review": 0, "auto_rejected": 0, "approved": 0, "rejected": 0}
        )
        if review_state is CandidateReviewState.PENDING:
            key = "pending_review" if verdict is CandidateVerdict.PENDING else "auto_rejected"
            tally[key] += count
        elif review_state is CandidateReviewState.APPROVED:
            tally["approved"] += count
        elif review_state is CandidateReviewState.REJECTED:
            tally["rejected"] += count
    return {
        source_id: CandidateCounts(
            **tallies.get(
                source_id, {"pending_review": 0, "auto_rejected": 0, "approved": 0, "rejected": 0}
            )
        )
        for source_id in source_ids
    }


def _page_counts(db: Session, source_ids: list[uuid.UUID]) -> dict[uuid.UUID, PageCounts]:
    """Page counts per website source from one grouped query (sources with no pages are absent)."""
    rows = db.execute(
        select(
            KnowledgeSourcePage.source_id,
            KnowledgeSourcePage.state,
            func.count(),
            func.count().filter(
                KnowledgeSourcePage.state == KnowledgePageState.OK,
                KnowledgeSourcePage.analysed_hash.is_distinct_from(
                    KnowledgeSourcePage.content_hash
                ),
            ),
        )
        .where(KnowledgeSourcePage.source_id.in_(source_ids))
        .group_by(KnowledgeSourcePage.source_id, KnowledgeSourcePage.state)
    ).all()
    tallies: dict[uuid.UUID, dict[str, int]] = {}
    for source_id, state, count, waiting in rows:
        tally = tallies.setdefault(
            source_id,
            {"ok": 0, "skipped": 0, "failed": 0, "vanished": 0, "waiting_analysis": 0},
        )
        tally[state.value] += count
        tally["waiting_analysis"] += waiting
    return {source_id: PageCounts(**tally) for source_id, tally in tallies.items()}


def _respond_many(db: Session, sources: list[KnowledgeSource]) -> list[SourceResponse]:
    """Responses for several sources, with candidate counts (and page counts for websites)."""
    counts = _counts(db, [source.id for source in sources])
    websites = [s.id for s in sources if s.source_type is KnowledgeSourceType.WEBSITE]
    page_counts = _page_counts(db, websites) if websites else {}
    empty_pages = PageCounts(ok=0, skipped=0, failed=0, vanished=0, waiting_analysis=0)
    return [
        SourceResponse(
            id=source.id,
            source_type=source.source_type,
            name=source.name,
            size_bytes=source.size_bytes,
            status=source.status,
            error_message=source.error_message,
            note=source.note,
            chunk_count=source.chunk_count,
            counts=counts[source.id],
            created_by=source.created_by,
            created_at=source.created_at,
            updated_at=source.updated_at,
            retired_at=source.retired_at,
            start_url=source.start_url,
            page_counts=(
                page_counts.get(source.id, empty_pages)
                if source.source_type is KnowledgeSourceType.WEBSITE
                else None
            ),
        )
        for source in sources
    ]


def respond(db: Session, source: KnowledgeSource) -> SourceResponse:
    """Response for one source."""
    return _respond_many(db, [source])[0]


def _find_active(db: Session, content_hash: str) -> KnowledgeSource | None:
    """The not-retired source with this content hash, if any."""
    return db.execute(
        select(KnowledgeSource).where(
            KnowledgeSource.content_hash == content_hash, KnowledgeSource.retired_at.is_(None)
        )
    ).scalar_one_or_none()


def _audit(
    db: Session,
    action: AuditAction,
    actor: User,
    source: KnowledgeSource,
    ip_address: str | None,
    summary: dict[str, object],
) -> None:
    """Write one audit row: the source id plus ids, counts and statuses, never its text."""
    record(
        db,
        action=action,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(source.id),
        summary=summary,
        ip_address=ip_address,
    )


@dataclass(frozen=True, slots=True)
class _NewSource:
    """What a create call needs to save a source (internal)."""

    source_type: KnowledgeSourceType
    name: str
    content_hash: str
    size_bytes: int
    storage_key: str | None
    text_body: str | None
    start_url: str | None = None  # websites only
    host: str | None = None  # websites only; goes into the audit row instead of the URL path


def _save_source(
    db: Session,
    actor: User,
    new: _NewSource,
    queue: SourceQueue,
    storage: FileStorage | None,
    ip_address: str | None,
) -> SourceUploadResponse:
    """Insert the source and its audit row, commit, queue the job; returns the response.

    A concurrent identical add loses at the unique index: the stored file is removed and the
    winner is returned, so a duplicate never leaves an orphan file behind.
    """
    source = KnowledgeSource(
        source_type=new.source_type,
        name=new.name,
        content_hash=new.content_hash,
        size_bytes=new.size_bytes,
        storage_key=new.storage_key,
        text_body=new.text_body,
        start_url=new.start_url,
        status=KnowledgeSourceStatus.UPLOADED,
        created_by=actor.id,
    )
    try:
        db.add(source)
        db.flush()
        _audit(
            db,
            AuditAction.KB_SOURCE_CREATED,
            actor,
            source,
            ip_address,
            {"source_type": source.source_type.value, "size_bytes": source.size_bytes}
            | ({"host": new.host} if new.host else {}),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        _delete_file(storage, new.storage_key)
        existing = _find_active(db, new.content_hash)
        if existing is None:
            raise
        return SourceUploadResponse(source=respond(db, existing), already_existed=True)
    except Exception:
        db.rollback()
        _delete_file(storage, new.storage_key)
        raise
    # Committed first, so the job never starts against an uncommitted source.
    if not queue(source.id):
        logger.info("knowledge source job already queued source_id=%s", source.id)
    return SourceUploadResponse(source=respond(db, source), already_existed=False)


def _delete_file(storage: FileStorage | None, key: str | None) -> None:
    """Remove a stored file; a failure is logged, never raised (cleanup must not hide the cause)."""
    if storage is None or key is None:
        return
    try:
        storage.delete(key)
    except StorageError:
        logger.warning("could not delete a knowledge file")


def add_document(
    db: Session,
    actor: User,
    *,
    source: BinaryIO,
    sha256: str,
    filename: str,
    storage: FileStorage,
    queue: SourceQueue,
    ip_address: str | None = None,
) -> SourceUploadResponse:
    """Check, store and register one uploaded document, then queue the pipeline (admin only).

    The caller has already enforced the size limit while receiving the body (413). The same
    content, not retired, returns the existing source. The document is read once here only to
    refuse a damaged, encrypted, empty or scanned (no text layer) file before anything is kept;
    the job reads it again from storage.

    Args:
        db: session; this function commits.
        source: seekable binary file with the whole upload.
        sha256: lowercase hex SHA-256 of the content.
        filename: the client's name for it (a label only, never a path).
        storage: the knowledge folder store.
        queue: queues the pipeline job (a recorder in tests).

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        DocumentRejectedError: not a PDF/DOCX/TXT/MD, damaged, encrypted, empty or a scan.
        StorageError: the file could not be saved.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    existing = _find_active(db, sha256)
    if existing is not None:
        return SourceUploadResponse(source=respond(db, existing), already_existed=True)
    extension = detect_extension(filename)
    source.seek(0)
    content = source.read()
    extract_blocks(content, extension)  # raises DocumentRejectedError for an unusable file
    key = new_storage_key(extension)
    storage.save(key, io.BytesIO(content))
    new = _NewSource(
        source_type=KnowledgeSourceType.DOCUMENT,
        name=clean_source_name(filename),
        content_hash=sha256,
        size_bytes=len(content),
        storage_key=key,
        text_body=None,
    )
    return _save_source(db, actor, new, queue, storage, ip_address)


def add_text(
    db: Session,
    actor: User,
    *,
    name: str,
    text: str,
    settings: Settings,
    queue: SourceQueue,
    ip_address: str | None = None,
) -> SourceUploadResponse:
    """Register pasted text as a source and queue the pipeline (admin only).

    Control characters are stripped before hashing, so the same text pasted twice (even with
    different line endings) is a duplicate.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        SourceTooLargeError: the text is longer than KNOWLEDGE_TEXT_MAX_CHARS.
        DocumentRejectedError: nothing readable is left after cleaning.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    cleaned = clean_text(text).strip()
    if len(cleaned) > settings.knowledge_text_max_chars:
        raise SourceTooLargeError
    text_to_blocks(cleaned)  # raises DocumentRejectedError when empty
    content_hash = hashlib.sha256(cleaned.encode()).hexdigest()
    existing = _find_active(db, content_hash)
    if existing is not None:
        return SourceUploadResponse(source=respond(db, existing), already_existed=True)
    new = _NewSource(
        source_type=KnowledgeSourceType.TEXT,
        name=clean_source_name(name) if name.strip() else PASTED_TEXT_LABEL,
        content_hash=content_hash,
        size_bytes=len(cleaned.encode()),
        storage_key=None,
        text_body=cleaned,
    )
    return _save_source(db, actor, new, queue, None, ip_address)


def add_website(
    db: Session,
    actor: User,
    *,
    url: str,
    settings: Settings,
    resolver: Resolver,
    queue: SourceQueue,
    ip_address: str | None = None,
) -> SourceUploadResponse:
    """Register a website start URL as a source and queue the crawl (admin only; T-611).

    The URL is fully checked BEFORE anything is stored or queued: http or https, ports 80 and
    443, no user name or password, a host name (never an IP address) under an allowed domain
    (KNOWLEDGE_WEB_ALLOWED_DOMAINS), and every address the name resolves to must be public. The
    same start URL (normalised) among sources that are not retired returns the existing source.
    The crawl itself re-checks every address, so this early check is a courtesy, not the guard.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        UrlRejectedError: the address may not be imported (the message says why).
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    checked = check_url(url, settings.knowledge_web_domains)
    resolve_public(checked.host, resolver)
    content_hash = hashlib.sha256(checked.url.encode()).hexdigest()
    existing = _find_active(db, content_hash)
    if existing is not None:
        return SourceUploadResponse(source=respond(db, existing), already_existed=True)
    new = _NewSource(
        source_type=KnowledgeSourceType.WEBSITE,
        name=checked.host,
        content_hash=content_hash,
        size_bytes=0,
        storage_key=None,
        text_body=None,
        start_url=checked.url,
        host=checked.host,
    )
    return _save_source(db, actor, new, queue, None, ip_address)


def resync_source(
    db: Session,
    actor: User,
    source_id: uuid.UUID,
    queue: SourceQueue,
    ip_address: str | None = None,
) -> SourceResponse:
    """Crawl a website source again by hand (admin only; there is no schedule yet, T-611).

    Only new or changed pages (by content hash) go through the AI steps again; unchanged pages
    are skipped; a page that disappeared is marked "vanished" and flagged in the source note, and
    its chunks and approved items are NOT retired automatically.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        SourceNotFoundError: no source has this ID.
        SourceStateError: not a website, retired, or still being processed.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    source = db.execute(
        select(KnowledgeSource).where(KnowledgeSource.id == source_id).with_for_update()
    ).scalar_one_or_none()
    if source is None:
        raise SourceNotFoundError
    resyncable = {KnowledgeSourceStatus.READY, KnowledgeSourceStatus.FAILED}
    if (
        source.source_type is not KnowledgeSourceType.WEBSITE
        or source.retired_at is not None
        or source.status not in resyncable
    ):
        raise SourceStateError
    source.status = KnowledgeSourceStatus.UPLOADED
    source.error_message = None
    _audit(
        db,
        AuditAction.KB_SOURCE_RESYNCED,
        actor,
        source,
        ip_address,
        {
            "source_type": source.source_type.value,
            "host": urlsplit(source.start_url or "").hostname,
        },
    )
    db.commit()
    if not queue(source.id):
        logger.info("knowledge source job already queued source_id=%s", source.id)
    return respond(db, source)


def list_pages(
    db: Session,
    actor: User,
    source_id: uuid.UUID,
    *,
    state: KnowledgePageState | None = None,
    limit: int,
    offset: int,
) -> PageListResponse:
    """The pages of a website source with their state and reason, ordered by URL (every role).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        SourceNotFoundError: no source has this ID.
    """
    _require(actor, Permission.VIEW_CONTENT_CONFIG)
    if db.get(KnowledgeSource, source_id) is None:
        raise SourceNotFoundError
    conditions = [KnowledgeSourcePage.source_id == source_id]
    if state is not None:
        conditions.append(KnowledgeSourcePage.state == state)
    total = db.scalar(select(func.count()).select_from(KnowledgeSourcePage).where(*conditions))
    rows = db.scalars(
        select(KnowledgeSourcePage)
        .where(*conditions)
        .order_by(KnowledgeSourcePage.url)
        .limit(limit)
        .offset(offset)
    ).all()
    return PageListResponse(
        items=[
            PageResponse(
                id=row.id,
                url=row.url,
                state=row.state,
                reason=row.reason,
                http_status=row.http_status,
                last_fetched_at=row.last_fetched_at,
            )
            for row in rows
        ],
        total=total or 0,
    )


def list_sources(
    db: Session, actor: User, *, include_retired: bool = False
) -> SourceListResponse:
    """List sources, newest first (every role may read, D-113).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
    """
    _require(actor, Permission.VIEW_CONTENT_CONFIG)
    query = select(KnowledgeSource).order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id)
    if not include_retired:
        query = query.where(KnowledgeSource.retired_at.is_(None))
    sources = list(db.scalars(query))
    return SourceListResponse(items=_respond_many(db, sources), total=len(sources))


def get_source(db: Session, actor: User, source_id: uuid.UUID) -> SourceResponse:
    """Return one source with its counts (every role may read).

    Raises:
        PermissionDeniedError: the actor may not view content settings.
        SourceNotFoundError: no source has this ID.
    """
    _require(actor, Permission.VIEW_CONTENT_CONFIG)
    source = db.get(KnowledgeSource, source_id)
    if source is None:
        raise SourceNotFoundError
    return respond(db, source)


def retry_source(
    db: Session, actor: User, source_id: uuid.UUID, queue: SourceQueue
) -> SourceResponse:
    """Run the pipeline again for a failed source (admin only).

    The failure message is cleared and the job queued again; the pipeline starts from scratch,
    so a source that failed on an AI outage needs no re-upload.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        SourceNotFoundError: no source has this ID.
        SourceStateError: the source is retired or did not fail.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    source = db.execute(
        select(KnowledgeSource).where(KnowledgeSource.id == source_id).with_for_update()
    ).scalar_one_or_none()
    if source is None:
        raise SourceNotFoundError
    if source.retired_at is not None or source.status is not KnowledgeSourceStatus.FAILED:
        raise SourceStateError
    source.status = KnowledgeSourceStatus.UPLOADED
    source.error_message = None
    db.commit()
    if not queue(source.id):
        logger.info("knowledge source job already queued source_id=%s", source.id)
    return respond(db, source)


def retire_source(
    db: Session,
    actor: User,
    source_id: uuid.UUID,
    *,
    retire_approved_items: bool,
    storage: FileStorage,
    ip_address: str | None = None,
) -> SourceRetireResponse:
    """Retire a source (admin only; final).

    Its candidates that no one has decided (shown or hidden) become `retired`, so they leave the
    review lists but are not remembered as rejected. Knowledge items already approved from it stay
    in use unless `retire_approved_items` is true, in which case they are retired too and the AI
    stops seeing them at once. The stored file is deleted after the commit, and the content hash
    becomes free again, so the same file can be added anew.

    Raises:
        PermissionDeniedError: the actor may not edit content settings.
        SourceNotFoundError: no source has this ID.
        SourceStateError: the source is already retired.
    """
    _require(actor, Permission.EDIT_CONTENT_CONFIG)
    source = db.execute(
        select(KnowledgeSource).where(KnowledgeSource.id == source_id).with_for_update()
    ).scalar_one_or_none()
    if source is None:
        raise SourceNotFoundError
    if source.retired_at is not None:
        raise SourceStateError
    source.retired_at = now()
    stored_key = source.storage_key
    source.storage_key = None
    candidates_retired = db.execute(
        update(KnowledgeCandidate)
        .where(
            KnowledgeCandidate.source_id == source.id,
            KnowledgeCandidate.review_state == CandidateReviewState.PENDING,
        )
        .values(review_state=CandidateReviewState.RETIRED, updated_at=now())
    ).rowcount
    items_retired = 0
    if retire_approved_items:
        items = db.scalars(
            select(KnowledgeItem)
            .join(KnowledgeCandidate, KnowledgeCandidate.knowledge_item_id == KnowledgeItem.id)
            .where(
                KnowledgeCandidate.source_id == source.id,
                KnowledgeCandidate.review_state == CandidateReviewState.APPROVED,
            )
            .with_for_update()
        ).all()
        for item in items:
            try:
                retire_in_place(db, actor, item, ip_address=ip_address)
                items_retired += 1
            except KnowledgeItemStateError:
                continue  # already retired by hand; nothing to do
    db.flush()
    _audit(
        db,
        AuditAction.KB_SOURCE_RETIRED,
        actor,
        source,
        ip_address,
        {
            "candidates_retired": candidates_retired,
            "items_retired": items_retired,
            "retire_approved_items": retire_approved_items,
        },
    )
    db.commit()
    _delete_file(storage, stored_key)
    return SourceRetireResponse(
        source=respond(db, source),
        candidates_retired=candidates_retired,
        items_retired=items_retired,
    )

