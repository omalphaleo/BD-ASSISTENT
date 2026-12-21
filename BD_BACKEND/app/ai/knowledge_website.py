"""The website stage of the knowledge pipeline: crawl, record pages, prepare chunks (T-611).

Needed so a website source can flow into the same chunk, AI and review steps as a document without
duplicating any of them. For a website source this module (1) crawls from the start URL with the
safe fetcher (content/knowledge_crawler.py) and writes progress ("Fetched 23 of up to 100 pages"),
(2) records every page's outcome in `knowledge_source_pages`, marking pages that vanished and
flagging them in the source note, and (3) hands on only the pages that are NEW or CHANGED (their
content hash differs from the hash already analysed) as paragraphs to chunk. Before a changed page
gets new chunks, its old chunks are cleaned up without losing any decision: chunks with no
candidates are deleted, the others are kept (with their candidates, so approved items and
rejection memory stay) and detached from the page, and candidates nobody decided on are retired.
Nothing here retires a knowledge item. Retry-safe: a page counts as analysed only when its
candidates are written, so a crashed run simply picks the page up again. The text stays untrusted.
"""

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, exists, select, update
from sqlalchemy.orm import Session

from app.ai.knowledge_notes import Notes
from app.config import Settings
from app.content.knowledge_crawler import CrawledPage, KnownPage, crawl
from app.content.knowledge_extract import Block
from app.content.knowledge_fetcher import Fetcher
from app.content.knowledge_urls import UrlRejectedError
from app.content.models import (
    CandidateReviewState,
    KnowledgeCandidate,
    KnowledgeChunk,
    KnowledgePageState,
    KnowledgeSource,
    KnowledgeSourcePage,
)
from app.core.clock import now

logger = logging.getLogger(__name__)

PROGRESS_EVERY_PAGES = 5
NO_PAGES_MESSAGE = "No readable pages were found on the website."
START_URL_REFUSED_MESSAGE = "The website address is no longer allowed to be imported."
UNCHANGED_NOTE = "No new or changed pages since the last crawl."


@dataclass(slots=True)
class PagePlan:
    """A page whose paragraphs must go through the chunk and AI steps."""

    page: KnowledgeSourcePage
    blocks: list[Block]


def _known_pages(pages: dict[str, KnowledgeSourcePage]) -> dict[str, KnownPage]:
    """The crawler's view of the stored page rows."""
    return {
        url: KnownPage(page.content_hash, page.analysed_hash, page.state)
        for url, page in pages.items()
    }


def _apply(page: KnowledgeSourcePage, result: CrawledPage) -> None:
    """Write one crawl outcome onto a page row; hashes of a page that was not read are kept."""
    page.state = result.state
    page.reason = result.reason
    if result.http_status is not None:
        page.http_status = result.http_status
    if result.state is KnowledgePageState.OK:
        page.content_hash = result.content_hash
        page.last_fetched_at = now()
    elif result.state is not KnowledgePageState.VANISHED:
        page.last_fetched_at = now()


def crawl_website(
    db: Session,
    source: KnowledgeSource,
    *,
    fetcher: Fetcher,
    settings: Settings,
    notes: Notes,
) -> list[PagePlan]:
    """Crawl the source's website, record every page and return the pages to analyse; commits.

    Raises:
        SourceFailedError-compatible UrlRejectedError is turned into the caller's failure: the
        start URL itself is refused now (for example the domain left the allow-list).
        UrlRejectedError: the start URL is no longer allowed.
    """
    pages = {
        page.url: page
        for page in db.scalars(
            select(KnowledgeSourcePage).where(KnowledgeSourcePage.source_id == source.id)
        )
    }

    def report_progress(fetched: int, cap: int) -> None:
        """Show "Fetched 23 of up to 100 pages" on the source while the crawl runs."""
        if fetched == 1 or fetched % PROGRESS_EVERY_PAGES == 0:
            source.note = f"Fetched {fetched} of up to {cap} pages."
            db.commit()

    limiter = getattr(fetcher, "limiter", None)
    result = crawl(
        source.start_url or "",
        fetcher=fetcher,
        settings=settings,
        known=_known_pages(pages),
        on_progress=report_progress,
        slow_down=limiter.slow_down if limiter is not None else None,
    )

    newly_vanished = 0
    plans: list[PagePlan] = []
    for outcome in result.pages:
        row = pages.get(outcome.url)
        if row is None:
            row = KnowledgeSourcePage(source_id=source.id, url=outcome.url, state=outcome.state)
            db.add(row)
            pages[outcome.url] = row
        elif (
            outcome.state is KnowledgePageState.VANISHED
            and row.state is not KnowledgePageState.VANISHED
        ):
            newly_vanished += 1
        _apply(row, outcome)
        if outcome.state is KnowledgePageState.OK and outcome.blocks is not None:
            plans.append(PagePlan(row, outcome.blocks))
    db.flush()
    for line in result.notes:
        notes.add(line)
    if newly_vanished:
        notes.add(
            f"{newly_vanished} page{'s' if newly_vanished != 1 else ''} from the earlier crawl "
            "could not be found any more (see the page list). Proof points already made from "
            "them were kept; retire them by hand if they are out of date."
        )
    db.commit()
    return plans


def has_readable_pages(db: Session, source_id: uuid.UUID) -> bool:
    """True if the source has at least one page that was read (now or in an earlier crawl)."""
    return (
        db.scalar(
            select(
                exists().where(
                    KnowledgeSourcePage.source_id == source_id,
                    KnowledgeSourcePage.state == KnowledgePageState.OK,
                )
            )
        )
        is True
    )


def prepare_page_for_chunks(db: Session, page: KnowledgeSourcePage) -> None:
    """Make room for the new chunks of a page (a changed page or a retry); does not commit.

    Candidates that nobody decided on, made from the page's old chunks, are retired (their text
    may be out of date, and retired candidates do not block the same sentence coming back). Old
    chunks with no candidates are deleted (nothing depends on them; on a retry they are the chunks
    of the failed run). Old chunks that still have candidates stay, so approved items and the
    rejection memory keep their source, but they are detached from the page.
    """
    old_chunk_ids = select(KnowledgeChunk.id).where(KnowledgeChunk.page_id == page.id)
    db.execute(
        update(KnowledgeCandidate)
        .where(
            KnowledgeCandidate.chunk_id.in_(old_chunk_ids),
            KnowledgeCandidate.review_state == CandidateReviewState.PENDING,
        )
        .values(review_state=CandidateReviewState.RETIRED, updated_at=now())
    )
    db.execute(
        delete(KnowledgeChunk).where(
            KnowledgeChunk.page_id == page.id,
            ~exists().where(KnowledgeCandidate.chunk_id == KnowledgeChunk.id),
        )
    )
    db.execute(
        update(KnowledgeChunk).where(KnowledgeChunk.page_id == page.id).values(page_id=None)
    )


def start_url_refused(error: UrlRejectedError) -> str:
    """The failure text for a start URL that is refused now (fixed wording)."""
    logger.info("knowledge website start url refused: %s", error.message)
    return START_URL_REFUSED_MESSAGE
