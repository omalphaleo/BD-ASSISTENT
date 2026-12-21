"""The safe web fetcher: the only code that touches the network for company knowledge (T-611).

Needed so the website import can read pages without ever being tricked into calling an internal
service (SSRF). Every request, and every redirect hop, goes through the same steps: the URL must
pass the allow-list and syntax rules (knowledge_urls.check_url); its host name is resolved here
and every resolved address must be public; the connection is then made to that already-checked IP
address, with the real host name in the Host header and in the TLS server name (SNI), so a second
DNS answer ("DNS rebinding") can never send the request somewhere else. Redirects are never
followed by the HTTP library: this module follows at most KNOWLEDGE_WEB_MAX_REDIRECTS of them by
hand and re-checks each, always to the address exactly as the server gave it (T-620: the
normalised form of a URL is only a dedupe key, never requested, or /blog -> /blog/ would loop).
The body is streamed and stops at the size cap; a total time limit and a per-phase timeout
apply. No cookies or credentials are ever sent, proxy settings from the environment are
ignored, and a global request rate is kept. Failure messages are fixed wording.
"""

import ipaddress
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import httpx

from app.config import Settings
from app.content.knowledge_urls import (
    DEFAULT_PORTS,
    CheckedUrl,
    Resolver,
    UrlRejectedError,
    check_url,
    resolve_public,
    system_resolver,
)

logger = logging.getLogger(__name__)

HTML_TYPES = frozenset({"text/html", "text/plain"})
ROBOTS_TYPES = frozenset({"text/plain"})
SITEMAP_TYPES = frozenset({"application/xml", "text/xml"})
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
MAX_ADDRESSES_TRIED = 3


class FetchSkippedError(Exception):
    """The page was deliberately not read (refused address, wrong type, too large)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class FetchFailedError(Exception):
    """The page could not be fetched (timeout, connection problem, HTTP error status)."""

    def __init__(self, reason: str, status: int | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


@dataclass(frozen=True, slots=True)
class FetchResponse:
    """A fetched page: its final URL (after redirects), status, content type and body."""

    url: str
    status: int
    content_type: str
    body: bytes
    redirects: tuple[str, ...] = ()


class Fetcher(Protocol):
    """What the crawler needs from a fetcher (tests pass a fake)."""

    def fetch(self, url: str, *, accept: frozenset[str]) -> FetchResponse:
        """Fetch one URL.

        Raises:
            FetchSkippedError: the URL or response is refused by the rules.
            FetchFailedError: the page could not be fetched.
        """
        ...


class RateLimiter:
    """Keeps at least `interval` seconds between requests (global for one crawl)."""

    def __init__(
        self,
        requests_per_second: float,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = 1.0 / requests_per_second
        self._monotonic = monotonic
        self._sleep = sleep
        self._last: float | None = None

    def slow_down(self, seconds: float) -> None:
        """Wait longer between requests (a robots.txt Crawl-delay); never faster."""
        self.interval = max(self.interval, seconds)

    def wait(self) -> None:
        """Block until the next request is allowed, then record it."""
        if self._last is not None:
            remaining = self._last + self.interval - self._monotonic()
            if remaining > 0:
                self._sleep(remaining)
        self._last = self._monotonic()


def _too_many_redirects(url: str) -> str:
    """The skip reason for a redirect loop or chain: says where it stopped, host and path only."""
    try:
        parts = urlsplit(url)
        where = f"{parts.hostname or ''}{parts.path or '/'}"
    except ValueError:
        return "Too many redirects."
    return f"Too many redirects (stopped at {where})."


def _ip_url(scheme: str, address: str, port: int, path_and_query: str) -> str:
    """The URL that connects to an already-checked IP address (IPv6 in brackets)."""
    host = f"[{address}]" if ipaddress.ip_address(address).version == 6 else address
    suffix = "" if port == DEFAULT_PORTS[scheme] else f":{port}"
    return f"{scheme}://{host}{suffix}{path_and_query}"


@dataclass(frozen=True, slots=True)
class _Hop:
    """The answer of one request, before redirects are handled (internal)."""

    url: str
    status: int
    content_type: str
    body: bytes
    location: str | None


class SafeFetcher:
    """Fetches pages under the rules in the module header. One instance serves one crawl."""

    def __init__(
        self,
        settings: Settings,
        *,
        resolver: Resolver = system_resolver,
        transport: httpx.BaseTransport | None = None,
        limiter: RateLimiter | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._resolver = resolver
        self._monotonic = monotonic
        self.limiter = limiter or RateLimiter(
            settings.knowledge_web_requests_per_second, monotonic=monotonic
        )
        # trust_env=False: proxy variables from the environment must not route around the checks.
        self._client = httpx.Client(
            transport=transport,
            follow_redirects=False,
            timeout=httpx.Timeout(settings.knowledge_web_timeout_seconds),
            trust_env=False,
        )

    def close(self) -> None:
        """Release the connections."""
        self._client.close()

    def __enter__(self) -> "SafeFetcher":
        """Use as `with SafeFetcher(settings) as fetcher:` so connections are always released."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close on leaving the block, whether or not it raised."""
        self.close()

    def fetch(self, url: str, *, accept: frozenset[str] = HTML_TYPES) -> FetchResponse:
        """Fetch `url`, following up to the redirect limit and re-checking every hop.

        Raises:
            FetchSkippedError: an address is refused (off the allow-list, private network, odd
                port or scheme, user name in the URL), too many redirects, a wrong content type,
                or a body over the size cap.
            FetchFailedError: timeout, connection problem or an HTTP error status.
        """
        current = url
        redirects: list[str] = []
        visited: set[str] = set()
        # The counter belongs to this one fetch: it starts again for every page, and the retries
        # over a host's addresses inside one hop are not redirects.
        for _ in range(self._settings.knowledge_web_max_redirects + 1):
            try:
                checked = check_url(current, self._settings.knowledge_web_domains)
                addresses = resolve_public(checked.host, self._resolver)
            except UrlRejectedError as error:
                # The same refusal applies to the first address and to every redirect hop.
                raise FetchSkippedError(error.message) from error
            if checked.exact_url in visited:
                raise FetchSkippedError(_too_many_redirects(checked.exact_url))
            visited.add(checked.exact_url)
            hop = self._request_hop(checked, addresses, accept)
            if hop.status in REDIRECT_STATUSES:
                if not hop.location:
                    raise FetchFailedError("The redirect had no target.", hop.status)
                redirects.append(hop.location)
                # Followed exactly as given, resolved against the URL that was just requested.
                current = urljoin(hop.url, hop.location)
                continue
            return FetchResponse(
                url=hop.url,
                status=hop.status,
                content_type=hop.content_type,
                body=hop.body,
                redirects=tuple(redirects),
            )
        raise FetchSkippedError(_too_many_redirects(current))

    def _request_hop(
        self, checked: CheckedUrl, addresses: list[str], accept: frozenset[str]
    ) -> _Hop:
        """One request to the first reachable checked address.

        Raises:
            FetchSkippedError / FetchFailedError: see `fetch`.
        """
        parts = urlsplit(checked.exact_url)
        path_and_query = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        host_header = (
            checked.host
            if checked.port == DEFAULT_PORTS[checked.scheme]
            else f"{checked.host}:{checked.port}"
        )
        headers = {
            "Host": host_header,
            "User-Agent": self._settings.knowledge_web_user_agent,
            "Accept": ", ".join(sorted(accept)),
        }
        last_error: FetchFailedError | None = None
        for address in addresses[:MAX_ADDRESSES_TRIED]:
            self.limiter.wait()
            target = _ip_url(checked.scheme, address, checked.port, path_and_query)
            try:
                return self._stream(checked.exact_url, target, headers, checked.host, accept)
            except httpx.ConnectError:
                last_error = FetchFailedError("The website could not be reached.")
            except httpx.TimeoutException as error:
                raise FetchFailedError("The website did not answer in time.") from error
            except httpx.HTTPError as error:
                raise FetchFailedError("The page could not be read.") from error
            finally:
                self._client.cookies.clear()  # never keep or send a cookie
        raise last_error or FetchFailedError("The website could not be reached.")

    def _stream(
        self, page_url: str, target: str, headers: dict[str, str], sni: str, accept: frozenset[str]
    ) -> _Hop:
        """Send the request and read the body in pieces, stopping at the size or time cap."""
        settings = self._settings
        deadline = self._monotonic() + settings.knowledge_web_timeout_seconds
        # sni_hostname makes TLS use (and verify the certificate for) the real host name even
        # though the connection goes to the checked IP address.
        request = self._client.build_request(
            "GET", target, headers=headers, extensions={"sni_hostname": sni}
        )
        response = self._client.send(request, stream=True)
        try:
            status = response.status_code
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if status in REDIRECT_STATUSES:
                return _Hop(page_url, status, content_type, b"", response.headers.get("location"))
            if status >= 400:
                raise FetchFailedError(f"The website answered with status {status}.", status)
            if content_type not in accept:
                raise FetchSkippedError("Not an HTML page (other content types are not read).")
            limit = settings.knowledge_web_max_page_bytes
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > limit:
                raise FetchSkippedError("The page is larger than the size limit.")
            body = bytearray()
            for piece in response.iter_bytes():
                body.extend(piece)
                if len(body) > limit:
                    raise FetchSkippedError("The page is larger than the size limit.")
                if self._monotonic() > deadline:
                    raise FetchFailedError("The website did not answer in time.")
            return _Hop(page_url, status, content_type, bytes(body), None)
        finally:
            response.close()
