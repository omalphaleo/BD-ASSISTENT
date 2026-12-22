"""The knowledge source pipeline: extract, chunk, pre-filter, write, judge, verify, dedupe (T-607).

T-611: a website source takes the same road. Its first stage is the crawl (ai/knowledge_website.py),
which records the pages and yields the paragraphs of new or changed pages only; everything after
that (chunking, redaction, pre-filter, Groq extract and judge, the number-and-name check, dedupe,
rejection memory, candidates) is the code below, unchanged. A re-sync adds chunks for changed
pages and leaves the rest, instead of starting from scratch.

Needed because a source must become reviewable proof points without any step being trusted
blindly. process_source() runs the whole chain for one source and moves its status forward at each
stage (uploaded, extracting, chunked, ready; failed with a readable message). Stages: read the
text; split it into chunks and store them redacted (emails, phones and LinkedIn URLs replaced;
chunks that had any are flagged); a rule-based pre-filter picks the proof-worthy chunks; Groq
writes candidate sentences from those; a second Groq pass judges them; a deterministic check
rejects any candidate with a number or name that is not in its own chunk ("not in source");
duplicates are removed (exact hash against everything seen before, which is also the rejection
memory, and a word-overlap measure for near-duplicates). Rejected candidates are kept hidden with
a reason. T-623: results are saved batch by batch (candidates of a few chunks at a time, each
chunk marked done in the same commit), every AI call goes through the pacer
(ai/knowledge_pacing.py), chunks are analysed best first, and a source whose AI calls stay
rate limited is paused (SourcePausedError), not failed, and continues from what was saved.
T-668: the time slice also limits the waits between AI calls, and the progress note is saved at
the start of the AI step and after every chunk. Caps
on chunks and AI calls (settings) leave a readable note on the source instead of failing
silently. A source that is retired meanwhile is left alone.
"""

import hashlib
import logging
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.adapter import AiProvider
from app.ai.knowledge_ingest import (
    MAX_PROOF_POINTS_PER_CHUNK,
    JudgeItem,
    extract_proof_points,
    judge_proof_points,
    read_knowledge_model,
)
from app.ai.knowledge_notes import Notes
from app.ai.knowledge_pacing import AiBusyError, AiPacer
from app.ai.knowledge_website import (
    NO_PAGES_MESSAGE,
    UNCHANGED_NOTE,
    PagePlan,
    crawl_website,
    has_readable_pages,
    prepare_page_for_chunks,
    start_url_refused,
)
from app.ai.payloads import redact_contact_details
from app.config import Settings
from app.content.knowledge_candidates import earlier_candidate_texts, known_candidate_hashes
from app.content.knowledge_chunking import ChunkDraft, chunk_blocks
from app.content.knowledge_extract import (
    Block,
    DocumentRejectedError,
    extract_blocks,
    text_to_blocks,
)
from app.content.knowledge_fetcher import Fetcher
from app.content.knowledge_filters import (
    candidate_hash,
    chunk_priority,
    is_near_duplicate,
    looks_proof_worthy,
    token_set,
    unsupported_details,
)
from app.content.knowledge_urls import UrlRejectedError
from app.content.models import (
    AutoRejectReason,
    CandidateVerdict,
    KnowledgeCandidate,
    KnowledgeChunk,
    KnowledgeSource,
    KnowledgeSourcePage,
    KnowledgeSourceStatus,
    KnowledgeSourceType,
)
from app.imports.errors import StorageError
from app.imports.storage import FileStorage

logger = logging.getLogger(__name__)

STORAGE_UNREADABLE_MESSAGE = "The stored file could not be read."
NO_CHUNKS_MESSAGE = "The document has no readable text."
# Readable failure texts kept on the source: fixed wording only, never document text.
AI_UNAVAILABLE_MESSAGE = "The AI service was not available. Try again later."
AI_INVALID_MESSAGE = "The AI answered in an unexpected format. Try again later."
UNEXPECTED_FAILURE_MESSAGE = "Processing failed unexpectedly."
# T-623: a rate-limited AI pauses the source instead of failing it.
PAUSED_NOTE = "Paused: waiting for the AI service. Continuing automatically."
DAILY_LIMIT_NOTE = "Paused: the daily AI limit was reached. Continuing automatically."
AI_BUSY_MESSAGE = "The AI service stayed busy. Use Retry to continue."
# One run works for about this long, then pauses so a worker is never held for hours.
ANALYSIS_SLICE_SECONDS = 600.0
# Extra time to judge and save what was extracted when the slice ends. With the 60 s limit per
# request, a run's AI step ends within about 12 minutes.
CLOSING_SECONDS = 60.0

# Opens a fetcher for a website crawl and closes it afterwards (a fake in tests).
FetcherFactory = Callable[[], AbstractContextManager[Fetcher]]
NO_FETCHER_MESSAGE = "Website import is not available."

# How the judge's reasons map to what the admin sees. "not_supported" is the judge saying the
# chunk does not back the sentence, which the admin reads as "not in source".
_JUDGE_REASONS = {
    "too_vague": AutoRejectReason.TOO_VAGUE,
    "not_useful": AutoRejectReason.NOT_USEFUL,
    "not_supported": AutoRejectReason.NOT_IN_SOURCE,
}


class SourceFailedError(Exception):
    """The source cannot be processed and retrying will not help; `message` is safe to show."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class SourcePausedError(Exception):
    """The AI was too busy or the time slice ended; progress is saved, the job continues later.

    `retry_after_seconds` is how long the AI service asked to wait, if it said; `daily_limit` is
    True when its per-day limit was reached.
    """

    def __init__(
        self, retry_after_seconds: float | None = None, *, daily_limit: bool = False
    ) -> None:
        """Keep what the task needs to schedule the next run."""
        super().__init__("the source is paused")
        self.retry_after_seconds = retry_after_seconds
        self.daily_limit = daily_limit


class PipelineOutcome(StrEnum):
    """What one run did."""

    READY = "ready"  # chunks and candidates were written and the source is ready
    SKIPPED = "skipped"  # the source is gone, retired or already ready: nothing was changed


@dataclass(slots=True)
class _Draft:
    """A candidate while it moves through the stages (internal)."""

    chunk: KnowledgeChunk
    text: str
    reason: AutoRejectReason | None = None  # first stage that rejected it


def mark_source_failed(db: Session, source_id: uuid.UUID, message: str) -> None:
    """Set a source to failed with a readable message (fixed wording, never document text)."""
    source = db.get(KnowledgeSource, source_id)
    if source is None or source.retired_at is not None:
        return
    source.status = KnowledgeSourceStatus.FAILED
    source.error_message = message
    db.commit()


def mark_source_paused(db: Session, source_id: uuid.UUID, note: str = PAUSED_NOTE) -> None:
    """Keep a source in the extracting status with the "Paused" note (T-623); not a failure."""
    source = db.get(KnowledgeSource, source_id)
    if source is None or source.retired_at is not None:
        return
    source.status = KnowledgeSourceStatus.EXTRACTING
    source.error_message = None
    source.note = note
    db.commit()


def ai_call_budget(eligible_chunks: int, *, max_calls: int, batch_size: int) -> int:
    """How many chunks may be sent to the extractor so that all AI calls stay within `max_calls`.

    Each extracted chunk costs one call and may add up to MAX_PROOF_POINTS_PER_CHUNK candidates,
    which the judge reads `batch_size` at a time. The result is the largest chunk count whose
    extraction calls plus judge calls fit the cap (0 when even one chunk does not fit).
    """
    allowed = 0
    for count in range(1, eligible_chunks + 1):
        judge_calls = -(-(count * MAX_PROOF_POINTS_PER_CHUNK) // batch_size)
        if count + judge_calls > max_calls:
            break
        allowed = count
    return allowed


def _load_blocks(source: KnowledgeSource, storage: FileStorage) -> list[Block]:
    """Read the source's text as paragraphs.

    Raises:
        SourceFailedError: the stored file is unreadable, or the document is unusable.
    """
    try:
        if source.source_type is KnowledgeSourceType.TEXT:
            return text_to_blocks(source.text_body or "")
        if source.storage_key is None:
            raise SourceFailedError(STORAGE_UNREADABLE_MESSAGE)
        with storage.open(source.storage_key) as stored:
            content = stored.read()
        return extract_blocks(content, source.storage_key.rsplit(".", maxsplit=1)[-1])
    except StorageError as error:
        raise SourceFailedError(STORAGE_UNREADABLE_MESSAGE) from error
    except DocumentRejectedError as error:
        raise SourceFailedError(error.message) from error


@dataclass(slots=True)
class _Group:
    """The paragraphs of one page (or of a whole document) that are chunked together."""

    page: KnowledgeSourcePage | None
    blocks: list[Block]


@dataclass(slots=True)
class _Stored:
    """The chunks that were saved and the website pages that were chunked completely."""

    chunks: list[KnowledgeChunk]
    done_pages: list[KnowledgeSourcePage]


def _store_chunks(
    db: Session,
    source: KnowledgeSource,
    groups: list[_Group],
    *,
    chunk_cap: int,
    noun: str,
    settings: Settings,
    notes: Notes,
) -> _Stored:
    """Chunk the text, redact each chunk, pre-filter it and save the rows; commits.

    Chunk numbers continue after the source's existing chunks (a re-sync adds to them). A page
    counts as done only if every one of its chunks was saved within the cap.

    Raises:
        SourceFailedError: no readable chunk was produced.
    """
    planned: list[tuple[KnowledgeSourcePage | None, ChunkDraft]] = [
        (group.page, draft) for group in groups for draft in chunk_blocks(group.blocks)
    ]
    if not planned:
        raise SourceFailedError(NO_CHUNKS_MESSAGE)
    if len(planned) > chunk_cap:
        notes.add(
            f"The {noun} was split into {len(planned)} parts; only the first {chunk_cap} were read."
        )
    kept = planned[:chunk_cap]
    highest = db.scalar(
        select(func.max(KnowledgeChunk.chunk_index)).where(KnowledgeChunk.source_id == source.id)
    )
    existing = db.scalar(
        select(func.count())
        .select_from(KnowledgeChunk)
        .where(KnowledgeChunk.source_id == source.id)
    )
    first_index = 0 if highest is None else highest + 1
    chunks: list[KnowledgeChunk] = []
    for offset, (page, draft) in enumerate(kept):
        text, removed = redact_contact_details(draft.text)
        chunks.append(
            KnowledgeChunk(
                source_id=source.id,
                page_id=page.id if page is not None else None,
                chunk_index=first_index + offset,
                text=text,
                location=draft.location,
                content_hash=hashlib.sha256(text.encode()).hexdigest(),
                had_contact_details=removed > 0,
                proof_worthy=looks_proof_worthy(text, min_chars=settings.knowledge_min_chunk_chars),
            )
        )
    db.add_all(chunks)
    source.chunk_count = (existing or 0) + len(chunks)
    source.status = KnowledgeSourceStatus.CHUNKED
    db.commit()
    wanted: dict[uuid.UUID, int] = {}
    saved: dict[uuid.UUID, int] = {}
    for page, _ in planned:
        if page is not None:
            wanted[page.id] = wanted.get(page.id, 0) + 1
    for page, _ in kept:
        if page is not None:
            saved[page.id] = saved.get(page.id, 0) + 1
    done = [group.page for group in groups if group.page is not None]
    complete = [page for page in done if saved.get(page.id, 0) == wanted.get(page.id, 0)]
    return _Stored(chunks, complete)


def _pending_chunks(db: Session, source_id: uuid.UUID) -> list[KnowledgeChunk]:
    """Chunks still waiting for the AI: promising, and no candidate written from them yet.

    This is the saved progress (T-623): a chunk leaves the list when its candidates are saved,
    or, when the AI found nothing (or everything was a repeat), when it is set to
    `proof_worthy = False` in the same commit. A repeat run therefore never analyses a chunk
    twice and never writes a candidate twice.
    """
    has_candidate = (
        select(KnowledgeCandidate.id).where(KnowledgeCandidate.chunk_id == KnowledgeChunk.id)
    ).exists()
    return list(
        db.scalars(
            select(KnowledgeChunk)
            .where(
                KnowledgeChunk.source_id == source_id,
                KnowledgeChunk.proof_worthy.is_(True),
                ~has_candidate,
            )
            .order_by(KnowledgeChunk.chunk_index)
        )
    )


def _rank_chunks(
    db: Session, source_id: uuid.UUID, chunks: list[KnowledgeChunk]
) -> list[KnowledgeChunk]:
    """Best chunks first: proof-looking pages, then figures and outcome words, then the rest."""
    urls = dict(
        db.execute(
            select(KnowledgeSourcePage.id, KnowledgeSourcePage.url).where(
                KnowledgeSourcePage.source_id == source_id
            )
        ).all()
    )
    return sorted(
        chunks,
        key=lambda chunk: (-chunk_priority(chunk.text, urls.get(chunk.page_id)), chunk.chunk_index),
    )


class _Analysis:
    """One analysis run over a source's pending chunks, saving after every batch (T-623)."""

    def __init__(
        self,
        db: Session,
        source: KnowledgeSource,
        *,
        provider: AiProvider,
        settings: Settings,
        pacer: AiPacer,
        sleep: Callable[[float], None],
        monotonic: Callable[[], float],
    ) -> None:
        """Keep the collaborators; `model` is read once so a run uses one model throughout."""
        self.db = db
        self.source = source
        self.provider = provider
        self.settings = settings
        self.pacer = pacer
        self.sleep = sleep
        self.monotonic = monotonic
        self.model = read_knowledge_model(db)
        self.waiting_chunks: list[KnowledgeChunk] = []  # extracted, not yet judged and saved
        self.waiting_drafts: list[_Draft] = []
        # On the pacer's clock: no extraction starts or waits past the first, no judge call past
        # the second. run() sets them.
        self.work_deadline: float | None = None
        self.closing_deadline: float | None = None

    def _judge(self, drafts: list[_Draft]) -> None:
        """Judge the drafts in batches and run the number-and-name check (sets `reason`)."""
        batch_size = self.settings.knowledge_judge_batch_size
        for start in range(0, len(drafts), batch_size):
            batch = drafts[start : start + batch_size]
            verdicts = judge_proof_points(
                [JudgeItem(str(i), d.chunk.text, d.text) for i, d in enumerate(batch)],
                provider=self.provider,
                settings=self.settings,
                model=self.model,
                sleep=self.sleep,
                pacer=self.pacer,
                label=f"judge chunks={sorted({d.chunk.chunk_index for d in batch})}",
                deadline=self.closing_deadline,
            )
            for offset, draft in enumerate(batch):
                verdict = verdicts.get(str(offset))
                if verdict is None:
                    draft.reason = AutoRejectReason.NOT_JUDGED
                elif not verdict.keep:
                    draft.reason = _JUDGE_REASONS.get(verdict.reason, AutoRejectReason.NOT_USEFUL)
        # Deterministic check: the AI's word is not enough for a number or a name.
        for draft in drafts:
            if draft.reason is None and unsupported_details(draft.text, draft.chunk.text):
                draft.reason = AutoRejectReason.NOT_IN_SOURCE

    def save_waiting(self) -> bool:
        """Judge, dedupe and save what is waiting, and mark those chunks done; commits.

        Returns:
            False when the source was retired meanwhile (nothing is saved), else True.

        Raises:
            AiBusyError: the judge call stayed rate limited; nothing was written.
        """
        chunks, drafts = self.waiting_chunks, self.waiting_drafts
        if not chunks:
            return True
        self._judge(drafts)
        to_store = _dedupe(self.db, drafts, self.settings)
        # Re-check under lock: the admin may have retired the source while the AI was working.
        self.db.refresh(self.source, with_for_update=True)
        if self.source.retired_at is not None:
            self.db.rollback()
            return False
        _add_candidates(self.db, self.source, to_store)
        # A chunk with no candidate (the AI found none, or all were repeats) is finished too.
        written = {draft.chunk.id for draft, _ in to_store}
        for chunk in chunks:
            if chunk.id not in written:
                chunk.proof_worthy = False
        self.db.commit()
        self.waiting_chunks, self.waiting_drafts = [], []
        return True

    def run(self, ordered: list[KnowledgeChunk], deadline: float) -> bool:
        """Analyse `ordered` chunks one by one, saving as it goes.

        Returns:
            False when the source was retired meanwhile, else True.

        Raises:
            SourcePausedError: the AI stayed rate limited through the retries, or the time slice
                ran out. Everything finished so far is already saved.
        """
        total = len(ordered)
        batch_size = self.settings.knowledge_judge_batch_size
        self.work_deadline = self.pacer.now() + ANALYSIS_SLICE_SECONDS
        self.closing_deadline = self.work_deadline + CLOSING_SECONDS
        try:
            if ordered:
                self._note_progress(0, total)
            for done, chunk in enumerate(ordered, start=1):
                if self.monotonic() >= deadline:
                    self.save_waiting()
                    raise SourcePausedError
                points = extract_proof_points(
                    chunk.text,
                    provider=self.provider,
                    settings=self.settings,
                    model=self.model,
                    sleep=self.sleep,
                    pacer=self.pacer,
                    label=f"extract chunk={chunk.chunk_index}",
                    deadline=self.work_deadline,
                )
                self.waiting_chunks.append(chunk)
                self.waiting_drafts.extend(_Draft(chunk, text) for text in points)
                self._note_progress(done, total)
                if not points:
                    continue  # kept until the next save, which also marks it done
                if len(self.waiting_drafts) >= batch_size and not self.save_waiting():
                    return False
            return self.save_waiting()
        except AiBusyError as error:
            try:
                self.save_waiting()
            except AiBusyError:
                self.db.rollback()  # the judge was limited too: those chunks are redone later
            raise SourcePausedError(
                error.retry_after_seconds, daily_limit=error.daily_limit
            ) from error

    def _note_progress(self, done: int, total: int) -> None:
        """Save where the AI step is, so the Sources screen can show it; commits."""
        self.source.note = f"Writing proof points: {done} of {total} chunks done."
        self.db.commit()


def _dedupe(db: Session, drafts: list[_Draft], settings: Settings) -> list[tuple[_Draft, str]]:
    """Step 7: drop exact repeats and mark near-duplicates; returns (draft, hash) to store.

    A draft whose normalised-text hash already belongs to a candidate that was not retired
    (rejected, approved or still waiting, from any source) is dropped without a trace: this is the
    rejection memory, so re-importing never shows it again. Exact repeats inside this run are
    dropped too. A draft that is only very similar (word overlap at or above the threshold) to an
    earlier or kept one is stored hidden as "duplicate" so an admin can still rescue it.
    """
    hashes = [candidate_hash(draft.text) for draft in drafts]
    known = known_candidate_hashes(db, hashes)
    earlier = [token_set(text) for text in earlier_candidate_texts(db)]
    kept: list[tuple[_Draft, str]] = []
    seen_hashes: set[str] = set()
    for draft, text_hash in zip(drafts, hashes, strict=True):
        if text_hash in known or text_hash in seen_hashes:
            continue
        seen_hashes.add(text_hash)
        tokens = token_set(draft.text)
        if draft.reason is None and is_near_duplicate(
            tokens, earlier, threshold=settings.knowledge_near_duplicate_threshold
        ):
            draft.reason = AutoRejectReason.DUPLICATE
        earlier.append(tokens)  # later drafts of this run are compared with this one too
        kept.append((draft, text_hash))
    return kept


def _website_groups(
    db: Session,
    source: KnowledgeSource,
    *,
    settings: Settings,
    fetcher_factory: FetcherFactory | None,
    notes: Notes,
) -> list[_Group]:
    """Crawl the website and return the pages that must be analysed (new or changed).

    Raises:
        SourceFailedError: no fetcher is configured, the start URL is refused now, or the website
            has no readable page at all.
    """
    if fetcher_factory is None:
        raise SourceFailedError(NO_FETCHER_MESSAGE)
    try:
        with fetcher_factory() as fetcher:
            plans: list[PagePlan] = crawl_website(
                db, source, fetcher=fetcher, settings=settings, notes=notes
            )
    except UrlRejectedError as error:
        raise SourceFailedError(start_url_refused(error)) from error
    for plan in plans:
        prepare_page_for_chunks(db, plan.page)
    if not plans:
        if not has_readable_pages(db, source.id):
            raise SourceFailedError(NO_PAGES_MESSAGE)
        notes.add(UNCHANGED_NOTE)
    return [_Group(plan.page, plan.blocks) for plan in plans]


def _add_candidates(
    db: Session, source: KnowledgeSource, to_store: list[tuple[_Draft, str]]
) -> None:
    """Add one candidate row per kept draft (rejected ones hidden with their reason)."""
    for draft, text_hash in to_store:
        rejected = draft.reason is not None
        db.add(
            KnowledgeCandidate(
                source_id=source.id,
                chunk_id=draft.chunk.id,
                text=draft.text,
                content_hash=text_hash,
                verdict=CandidateVerdict.AUTO_REJECTED if rejected else CandidateVerdict.PENDING,
                auto_reason=draft.reason,
            )
        )


def _pages_fully_analysed(db: Session, source_id: uuid.UUID) -> list[KnowledgeSourcePage]:
    """Pages that have chunks, none of them still waiting, and an unanalysed content hash."""
    waiting_pages = {chunk.page_id for chunk in _pending_chunks(db, source_id)}
    chunked_pages = set(
        db.scalars(
            select(KnowledgeChunk.page_id).where(
                KnowledgeChunk.source_id == source_id, KnowledgeChunk.page_id.is_not(None)
            )
        )
    )
    pages = db.scalars(
        select(KnowledgeSourcePage).where(KnowledgeSourcePage.id.in_(chunked_pages - waiting_pages))
    )
    return [page for page in pages if page.analysed_hash != page.content_hash]


def _finish(
    db: Session,
    source: KnowledgeSource,
    done_pages: list[KnowledgeSourcePage],
    notes: Notes,
) -> PipelineOutcome:
    """Mark the website pages analysed and the source ready (unless it was retired meanwhile).

    The candidates were already saved batch by batch (T-623). A page counts as analysed only
    here, after every one of its chunks is done, so a repeat run never skips a half-read page.
    """
    db.refresh(source, with_for_update=True)
    if source.retired_at is not None:
        db.rollback()
        return PipelineOutcome.SKIPPED
    for page in done_pages:
        page.analysed_hash = page.content_hash
    source.note = notes.text()
    source.status = KnowledgeSourceStatus.READY
    db.commit()
    logger.info("knowledge source ready source_id=%s chunks=%s", source.id, source.chunk_count)
    return PipelineOutcome.READY


def process_source(
    db: Session,
    source_id: uuid.UUID,
    *,
    provider: AiProvider,
    settings: Settings,
    storage: FileStorage,
    sleep: Callable[[float], None] = time.sleep,
    fetcher_factory: FetcherFactory | None = None,
    pacer: AiPacer | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> PipelineOutcome:
    """Run the whole pipeline for one source; a repeat run continues from the saved progress.

    A source that is gone, retired or already ready is skipped. Progress is saved as it goes
    (T-623): the chunks are committed first, then the candidates of each batch of chunks, and a
    chunk leaves the waiting list when its result is saved (see `_pending_chunks`). A run that
    finds chunks still waiting (a paused or failed earlier run) skips reading, crawling and
    chunking and analyses only those, so Retry and the automatic continuation never start over
    and never write a candidate twice. A fresh website re-sync keeps its chunks and candidates
    and adds chunks for new or changed pages only (see ai/knowledge_website.py). Chunks are
    analysed best first, paced by `pacer` (one shared pacer per worker process in production).

    Args:
        db: session; this function commits.
        source_id: the source to process.
        provider: the text provider (Groq, or the fake in tests).
        settings: caps, batch size, thresholds, AI timeout and pacing.
        storage: the knowledge document store.
        sleep: waiting function for AI waits; tests pass a no-op.
        fetcher_factory: opens the safe web fetcher; needed only for website sources.
        pacer: spaces and retries the AI calls; defaults to one built from `settings`.
        monotonic: clock for the time slice; tests pass a fake.

    Raises:
        SourceFailedError: the source cannot be read or has no text; retrying will not help.
        SourcePausedError: the AI stayed rate limited or the time slice ended; progress is saved
            and the caller schedules the same job again.
        AiUnavailableError / AiInvalidOutputError: a model call failed for another reason.
    """
    source = db.execute(
        select(KnowledgeSource).where(KnowledgeSource.id == source_id).with_for_update()
    ).scalar_one_or_none()
    if (
        source is None
        or source.retired_at is not None
        or source.status is KnowledgeSourceStatus.READY
    ):
        db.rollback()
        return PipelineOutcome.SKIPPED
    is_website = source.source_type is KnowledgeSourceType.WEBSITE
    waiting = _pending_chunks(db, source.id)
    chunk_total = db.scalar(
        select(func.count())
        .select_from(KnowledgeChunk)
        .where(KnowledgeChunk.source_id == source.id)
    )
    # Chunks of a paused or failed run are continued, not rebuilt. A ready website being
    # re-synced has none waiting, so it crawls for new or changed pages as before.
    resuming = bool(chunk_total) and (not is_website or bool(waiting))
    # A continued run has its chunks and goes straight to the AI step; `chunked` is the status of
    # that step, which the Sources screen shows as "Writing proof points" (T-666).
    source.status = (
        KnowledgeSourceStatus.CHUNKED if resuming else KnowledgeSourceStatus.EXTRACTING
    )
    source.error_message = None
    source.note = None
    db.commit()

    notes = Notes()
    done_pages: list[KnowledgeSourcePage] = []
    if is_website:
        chunk_cap, max_calls, noun = (
            settings.knowledge_web_max_chunks,
            settings.knowledge_web_max_ai_calls,
            "pages",
        )
    else:
        chunk_cap, max_calls, noun = (
            settings.knowledge_max_chunks_per_source,
            settings.knowledge_max_ai_calls_per_source,
            "text",
        )
    if not resuming:
        if is_website:
            groups = _website_groups(
                db, source, settings=settings, fetcher_factory=fetcher_factory, notes=notes
            )
        else:
            groups = [_Group(None, _load_blocks(source, storage))]
        if not groups:  # a re-sync found nothing new or changed
            return _finish(db, source, [], notes)
        stored = _store_chunks(
            db, source, groups, chunk_cap=chunk_cap, noun=noun, settings=settings, notes=notes
        )
        done_pages = stored.done_pages
        waiting = [chunk for chunk in stored.chunks if chunk.proof_worthy]

    ordered = _rank_chunks(db, source.id, waiting)
    # The AI-call cap covers a whole run chain: when continuing, chunks that already gave
    # candidates used calls. (A chunk that gave none is not counted; see the report of T-623.)
    analysed_before = 0
    if resuming:
        analysed_before = (
            db.scalar(
                select(func.count(func.distinct(KnowledgeCandidate.chunk_id))).where(
                    KnowledgeCandidate.source_id == source.id
                )
            )
            or 0
        )
    allowed_total = ai_call_budget(
        analysed_before + len(ordered),
        max_calls=max_calls,
        batch_size=settings.knowledge_judge_batch_size,
    )
    allowed_now = max(0, allowed_total - analysed_before)
    if allowed_now < len(ordered):
        notes.add(
            f"Reached the limit of {max_calls} AI calls: "
            f"{analysed_before + allowed_now} of {analysed_before + len(ordered)} "
            "promising parts were analysed."
        )
    analysis = _Analysis(
        db,
        source,
        provider=provider,
        settings=settings,
        pacer=pacer or AiPacer(settings.knowledge_ai_min_gap_seconds, sleep=sleep),
        sleep=sleep,
        monotonic=monotonic,
    )
    if not analysis.run(ordered[:allowed_now], monotonic() + ANALYSIS_SLICE_SECONDS):
        return PipelineOutcome.SKIPPED
    # Chunks the cap left out are finished for good (the note above says so), so they are not
    # mistaken for paused work by the next run.
    for chunk in ordered[allowed_now:]:
        chunk.proof_worthy = False
    db.commit()
    if resuming:
        done_pages = _pages_fully_analysed(db, source.id)
    return _finish(db, source, done_pages, notes)
