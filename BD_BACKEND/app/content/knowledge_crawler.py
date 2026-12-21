"""Breadth-first crawl of one company website, with robots.txt and sitemap support (T-611).

Needed so a start URL becomes a set of readable pages without ever overloading or leaving the
site. The crawl starts at the start URL, reads robots.txt (and obeys it, including a Crawl-delay),
reads the sitemap when there is one, then follows links breadth-first. Rules: only hosts under the
start host's allow-listed domain; URLs are normalised so one page has one identity; junk and
non-HTML URLs are skipped with a recorded reason; a page is read once (by URL and by content
hash); limits on pages, depth and total time stop the crawl with a readable note, never silently.
Page identity (T-620): the normalised URL (no trailing slash, fragment or tracking parameters) is
only the dedupe key and the stored page key; pages are requested at the address exactly as it was
linked, and redirects are followed to the exact address the server gives, so /blog and /blog/ are
one page and a trailing-slash redirect cannot loop. The page cap counts pages actually read, not
skipped or failed addresses; a separate attempt bound keeps a broken site from running on.
Every network call goes through the injected Fetcher (the safe fetcher in production, a fake in
tests), so this module holds no socket code. The result says, per page, what happened and, for
new or changed pages only, the paragraphs to analyse; unchanged pages are not handed on again.
No database access here: the caller stores the result.
"""

import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from lxml import etree

from app.config import Settings
from app.content.knowledge_extract import Block
from app.content.knowledge_fetcher import (
    HTML_TYPES,
    ROBOTS_TYPES,
    SITEMAP_TYPES,
    Fetcher,
    FetchFailedError,
    FetchSkippedError,
)
from app.content.knowledge_html import PageUnreadableError, extract_page
from app.content.knowledge_urls import (
    UrlRejectedError,
    check_url,
    domain_for_host,
    junk_reason,
    normalise_url,
)
from app.content.models import KnowledgePageState

logger = logging.getLogger(__name__)

MAX_CRAWL_DELAY_SECONDS = 10.0
MAX_SITEMAP_FILES = 5
MAX_SKIPPED_RECORDS = 500  # junk and file links are recorded, but never without a bound
QUEUE_LIMIT_FACTOR = 5  # links waiting at once: at most this many times the page limit
ATTEMPT_LIMIT_FACTOR = 3  # fetch attempts (read, failed, skipped): at most this times the cap
GONE_STATUSES = frozenset({404, 410})
ROBOTS_UNREADABLE_REASON = "robots.txt could not be read, so the page was not fetched."

ProgressCallback = Callable[[int, int], None]


@dataclass(frozen=True, slots=True)
class KnownPage:
    """What an earlier crawl stored for a page (read from the database by the caller)."""

    content_hash: str | None
    analysed_hash: str | None
    state: KnowledgePageState


@dataclass(slots=True)
class CrawledPage:
    """What this crawl did with one URL. `blocks` is set only for a page that must be analysed."""

    url: str
    state: KnowledgePageState
    reason: str | None = None
    http_status: int | None = None
    content_hash: str | None = None
    blocks: list[Block] | None = None


@dataclass(slots=True)
class CrawlResult:
    """Everything one crawl produced."""

    pages: list[CrawledPage] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    complete: bool = True  # False when a cap stopped the crawl before the queue was empty
    fetched: int = 0


class _Robots:
    """The robots.txt rules of one host (or "deny all" when the file could not be read)."""

    def __init__(self, parser: RobotFileParser | None, *, deny_all: bool, token: str) -> None:
        self._parser = parser
        self._deny_all = deny_all
        self._token = token

    def allows(self, url: str) -> bool:
        """True if the rules let our bot fetch the URL."""
        if self._deny_all:
            return False
        return True if self._parser is None else self._parser.can_fetch(self._token, url)

    def delay(self) -> float:
        """The Crawl-delay for our bot in seconds (0 when there is none)."""
        if self._parser is None:
            return 0.0
        value = self._parser.crawl_delay(self._token)
        return min(float(value), MAX_CRAWL_DELAY_SECONDS) if value else 0.0

    def sitemaps(self) -> list[str]:
        """Sitemap URLs listed in robots.txt."""
        return list(self._parser.site_maps() or []) if self._parser is not None else []


class _Crawl:
    """The state of one crawl (internal; use `crawl`)."""

    def __init__(
        self,
        start_url: str,
        *,
        fetcher: Fetcher,
        settings: Settings,
        known: dict[str, KnownPage],
        on_progress: ProgressCallback | None,
        slow_down: Callable[[float], None] | None,
        monotonic: Callable[[], float],
    ) -> None:
        self.fetcher = fetcher
        self.settings = settings
        self.known = known
        self.on_progress = on_progress
        self.slow_down = slow_down
        self.monotonic = monotonic
        self.start = check_url(start_url, settings.knowledge_web_domains)
        self.token = settings.knowledge_web_user_agent.split("/", maxsplit=1)[0]
        self.result = CrawlResult()
        self.queue: deque[tuple[str, int]] = deque()
        self.seen: set[str] = set()
        # Normalised key -> the address exactly as linked, which is what gets requested (T-620).
        self.exact: dict[str, str] = {self.start.url: self.start.exact_url}
        self.attempts = 0
        self.content_hashes: set[str] = set()
        self.robots: dict[str, _Robots] = {}
        self.depth_cut = 0
        self.queue_overflow = 0
        self.skipped_records = 0

    # --- scope and queue -------------------------------------------------------------

    def in_scope(self, url: str) -> bool:
        """True if the URL's host is under the start host's allow-listed domain."""
        return domain_for_host(urlsplit(url).hostname or "", (self.start.domain,)) is not None

    def enqueue(self, raw: str, depth: int, base: str | None) -> None:
        """Normalise a discovered link and queue it if it is new, in scope and worth fetching."""
        try:
            checked = check_url(raw, self.settings.knowledge_web_domains, base=base)
        except UrlRejectedError:
            return  # mailto:, javascript:, an IP address, another site ...: not a page to visit
        url = checked.url
        if url in self.seen or not self.in_scope(url):
            return
        self.seen.add(url)
        self.exact[url] = checked.exact_url
        reason = junk_reason(url)
        if reason is not None:
            self.record(CrawledPage(url, KnowledgePageState.SKIPPED, reason))
            return
        if depth > self.settings.knowledge_web_max_depth:
            self.depth_cut += 1
            return
        if len(self.queue) >= self.settings.knowledge_web_max_pages * QUEUE_LIMIT_FACTOR:
            self.queue_overflow += 1
            return
        self.queue.append((url, depth))

    def record(self, page: CrawledPage) -> None:
        """Keep a page result; skipped records are bounded so a link-heavy site cannot flood us."""
        if page.state is KnowledgePageState.SKIPPED:
            if self.skipped_records >= MAX_SKIPPED_RECORDS:
                return
            self.skipped_records += 1
        self.result.pages.append(page)

    # --- robots.txt and sitemap --------------------------------------------------------

    def rules_for(self, url: str) -> _Robots:
        """The robots rules of the URL's host, fetched once per host."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self.robots:
            return self.robots[origin]
        rules = self._read_robots(origin)
        self.robots[origin] = rules
        if self.slow_down is not None and rules.delay() > 0:
            self.slow_down(rules.delay())
        return rules

    def _read_robots(self, origin: str) -> _Robots:
        """Fetch and parse robots.txt.

        A missing file (4xx) allows everything; an unreadable one (server error, timeout) denies
        everything for that host, the cautious reading.
        """
        try:
            response = self.fetcher.fetch(f"{origin}/robots.txt", accept=ROBOTS_TYPES)
        except FetchSkippedError:
            return _Robots(None, deny_all=False, token=self.token)
        except FetchFailedError as error:
            if error.status is not None and 400 <= error.status < 500:
                return _Robots(None, deny_all=False, token=self.token)
            self.result.notes.append(
                f"robots.txt of {urlsplit(origin).hostname} could not be read, so that host "
                "was not crawled."
            )
            return _Robots(None, deny_all=True, token=self.token)
        parser = RobotFileParser()
        parser.parse(response.body.decode("utf-8", errors="replace").splitlines())
        return _Robots(parser, deny_all=False, token=self.token)

    def discover_sitemap(self) -> None:
        """Queue the same-domain URLs of the sitemap (robots.txt lists it, else /sitemap.xml)."""
        rules = self.rules_for(self.start.url)
        candidates = rules.sitemaps() or [f"{self.start.scheme}://{self.start.host}/sitemap.xml"]
        to_read = deque(candidates[:MAX_SITEMAP_FILES])
        files = 0
        urls: list[str] = []
        while to_read and files < MAX_SITEMAP_FILES:
            files += 1
            sitemap_url = to_read.popleft()
            try:
                if not self.in_scope(normalise_url(sitemap_url)):
                    continue
                response = self.fetcher.fetch(sitemap_url, accept=SITEMAP_TYPES)
            except (UrlRejectedError, FetchSkippedError, FetchFailedError):
                continue  # a missing or unusable sitemap just means link discovery only
            children, pages = parse_sitemap(response.body)
            to_read.extend(children[: MAX_SITEMAP_FILES - files])
            urls.extend(pages)
        limit = self.settings.knowledge_web_max_sitemap_urls
        if len(urls) > limit:
            self.result.notes.append(
                f"The sitemap lists {len(urls)} pages; only {limit} were used."
            )
        for url in urls[:limit]:
            if self.in_scope_safe(url):
                self.enqueue(url, 1, None)  # robots.txt is checked when the page is visited

    def in_scope_safe(self, url: str) -> bool:
        """`in_scope` for text that may not be a clean URL."""
        try:
            return self.in_scope(normalise_url(url))
        except UrlRejectedError:
            return False

    # --- the crawl itself --------------------------------------------------------------

    def run(self) -> CrawlResult:
        """Run the crawl and return what happened."""
        settings = self.settings
        started = self.monotonic()
        self.seen.add(self.start.url)
        self.queue.append((self.start.url, 0))
        self.discover_sitemap()
        while self.queue:
            if self.result.fetched >= settings.knowledge_web_max_pages:
                self.result.complete = False
                self.result.notes.append(
                    f"Stopped at the limit of {settings.knowledge_web_max_pages} pages; "
                    f"{len(self.queue)} more were found but not read."
                )
                break
            if self.attempts >= settings.knowledge_web_max_pages * ATTEMPT_LIMIT_FACTOR:
                self.result.complete = False
                self.result.notes.append(
                    f"Stopped after {self.attempts} addresses were tried; "
                    f"{len(self.queue)} more were found but not read."
                )
                break
            if self.monotonic() - started > settings.knowledge_web_max_total_seconds:
                self.result.complete = False
                self.result.notes.append(
                    "Stopped after the time limit of "
                    f"{_duration_text(settings.knowledge_web_max_total_seconds)}; "
                    f"{len(self.queue)} pages were not read."
                )
                break
            url, depth = self.queue.popleft()
            self.visit(url, depth)
        if self.depth_cut:
            self.result.notes.append(
                f"Pages more than {settings.knowledge_web_max_depth} links from the start page "
                f"were not followed ({self.depth_cut} links)."
            )
        if self.queue_overflow:
            self.result.complete = False
            self.result.notes.append(
                f"{self.queue_overflow} links were ignored (too many queued)."
            )
        self.mark_vanished()
        return self.result

    def visit(self, url: str, depth: int) -> None:
        """Fetch one queued URL and record what happened."""
        request_url = self.exact.get(url, url)
        if not self.rules_for(request_url).allows(request_url):
            self.record(
                CrawledPage(url, KnowledgePageState.SKIPPED, "Blocked by robots.txt.")
            )
            return
        self.attempts += 1
        if self.on_progress is not None:
            # The page about to be read; the count only grows when a page really was read.
            self.on_progress(self.result.fetched + 1, self.settings.knowledge_web_max_pages)
        try:
            response = self.fetcher.fetch(request_url, accept=HTML_TYPES)
        except FetchSkippedError as error:
            self.record(CrawledPage(url, KnowledgePageState.SKIPPED, error.reason))
            return
        except FetchFailedError as error:
            self.record(self.failure(url, error))
            return
        # A page was read: only now does it count against the page cap.
        self.result.fetched += 1
        final = self.final_url(response.url)
        if final is None:
            self.record(
                CrawledPage(url, KnowledgePageState.SKIPPED, "Redirected to another domain.")
            )
            return
        if final != url:
            if final in self.seen:
                self.record(
                    CrawledPage(
                        url, KnowledgePageState.SKIPPED, "Redirects to a page already read."
                    )
                )
                return
            self.seen.add(final)
        try:
            content = extract_page(response.body, response.content_type, final)
        except PageUnreadableError as error:
            self.record(CrawledPage(final, KnowledgePageState.SKIPPED, error.message))
            return
        if content.text_hash in self.content_hashes:
            self.record(
                CrawledPage(final, KnowledgePageState.SKIPPED, "Same content as another page.")
            )
            return
        self.content_hashes.add(content.text_hash)
        previous = self.known.get(final)
        unchanged = previous is not None and previous.analysed_hash == content.text_hash
        self.record(
            CrawledPage(
                final,
                KnowledgePageState.OK,
                http_status=response.status,
                content_hash=content.text_hash,
                blocks=None if unchanged else content.blocks,
            )
        )
        for href in content.links:
            self.enqueue(href, depth + 1, final)

    def failure(self, url: str, error: FetchFailedError) -> CrawledPage:
        """A page that could not be fetched: gone (404/410) if read before, else failed."""
        previous = self.known.get(url)
        was_read = previous is not None and previous.state is KnowledgePageState.OK
        if error.status in GONE_STATUSES and was_read:
            return CrawledPage(
                url, KnowledgePageState.VANISHED, "The page no longer exists.", error.status
            )
        return CrawledPage(url, KnowledgePageState.FAILED, error.reason, error.status)

    def final_url(self, answered: str) -> str | None:
        """The normalised URL the page was finally served from, or None if it left the scope."""
        try:
            final = normalise_url(answered)
        except UrlRejectedError:
            return None
        return final if self.in_scope(final) else None

    def mark_vanished(self) -> None:
        """Pages read before but not found by a complete crawl become `vanished`.

        An incomplete crawl (a cap stopped it) proves nothing about the pages it did not reach, so
        they stay as they were.
        """
        if not self.result.complete:
            return
        touched = {page.url for page in self.result.pages}
        for url, previous in self.known.items():
            if url in touched or previous.state is not KnowledgePageState.OK:
                continue
            self.result.pages.append(
                CrawledPage(
                    url,
                    KnowledgePageState.VANISHED,
                    "Not found by the latest crawl.",
                    content_hash=previous.content_hash,
                )
            )


def _duration_text(seconds: float) -> str:
    """A limit in plain words: "20 minutes" or "45 seconds"."""
    if seconds >= 60:
        return f"{int(seconds // 60)} minutes"
    return f"{int(seconds)} seconds"


def parse_sitemap(content: bytes) -> tuple[list[str], list[str]]:
    """Read a sitemap: returns (child sitemap URLs, page URLs); both empty if it is unusable.

    A sitemap is untrusted XML, so DOCTYPE and entity declarations are refused outright (no
    entity expansion, no external files) and the parser is told not to load anything.
    """
    head = content[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in content.lower():
        return [], []
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False, recover=False
    )
    try:
        root = etree.fromstring(content, parser=parser)  # noqa: S320 (hardened parser above)
    except etree.XMLSyntaxError:
        return [], []
    name = etree.QName(root).localname
    locations = [
        (element.text or "").strip() for element in root.iter("{*}loc") if element.text
    ]
    if name == "sitemapindex":
        return locations, []
    return ([], locations) if name == "urlset" else ([], [])


def crawl(
    start_url: str,
    *,
    fetcher: Fetcher,
    settings: Settings,
    known: dict[str, KnownPage] | None = None,
    on_progress: ProgressCallback | None = None,
    slow_down: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> CrawlResult:
    """Crawl a website from `start_url` and report every page's outcome.

    Args:
        start_url: the start URL (checked against the allow-list again here).
        fetcher: the safe fetcher (a fake in tests).
        settings: limits, allow-list and user agent.
        known: pages from an earlier crawl, so unchanged pages are not handed on for analysis.
        on_progress: called with (pages fetched so far, page limit) before each page.
        slow_down: called with a robots.txt Crawl-delay so the rate limiter can follow it.
        monotonic: clock for the total time limit (tests pass a fake).

    Raises:
        UrlRejectedError: the start URL itself is not allowed.
    """
    return _Crawl(
        start_url,
        fetcher=fetcher,
        settings=settings,
        known=known or {},
        on_progress=on_progress,
        slow_down=slow_down,
        monotonic=monotonic,
    ).run()
