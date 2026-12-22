"""Test helpers for the website import: a fake site, a fake DNS resolver and a fake clock (T-611).

Needed so every crawler, fetcher and pipeline test runs with NO real network: `FakeSite` answers
the requests that the safe fetcher makes through an httpx.MockTransport (keyed by the Host header
and path, exactly as a real server would see them), `FakeResolver` stands in for DNS, and
`FakeClock` lets the rate limiter and the time limits run without waiting. Everything is synthetic
("Acme Test Co" at alphaleo.tech). `make_fetcher` returns the real SafeFetcher wired to these.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import httpx

from app.config import Settings, get_settings
from app.content.knowledge_fetcher import RateLimiter, SafeFetcher
from app.content.knowledge_urls import UrlRejectedError

PUBLIC_IP = "93.184.216.34"
HTML = "text/html; charset=utf-8"


class FakeClock:
    """A clock that only moves when something sleeps or a test advances it."""

    def __init__(self) -> None:
        self.time = 1000.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        """The current fake time in seconds."""
        return self.time

    def sleep(self, seconds: float) -> None:
        """Advance the fake time instead of waiting."""
        self.sleeps.append(seconds)
        self.time += seconds

    def advance(self, seconds: float) -> None:
        """Move time forward (a slow server)."""
        self.time += seconds


class FakeResolver:
    """DNS stand-in: host -> addresses. Unlisted hosts get `default` (a public address)."""

    def __init__(
        self, mapping: dict[str, list[str]] | None = None, default: list[str] | None = None
    ) -> None:
        self.mapping = mapping or {}
        self.default = [PUBLIC_IP] if default is None else default
        self.calls: list[str] = []

    def __call__(self, host: str) -> list[str]:
        """Return the addresses for a host, or refuse like an unresolvable name."""
        self.calls.append(host)
        addresses = self.mapping.get(host, self.default)
        if not addresses:
            raise UrlRejectedError("The website address could not be resolved.")
        return addresses


@dataclass(slots=True)
class _Reply:
    """What the fake site answers for one URL."""

    status: int
    headers: dict[str, str]
    body: bytes
    error: Exception | None = None
    stream: Callable[[], Iterator[bytes]] | None = None


class FakeSite:
    """A tiny web server: pages by URL, redirects, faults and a log of every request it saw."""

    def __init__(self) -> None:
        self.replies: dict[str, _Reply] = {}
        self.requests: list[httpx.Request] = []
        self.clock = FakeClock()
        self.request_times: list[float] = []

    # --- building the site -------------------------------------------------------------

    def page(
        self,
        url: str,
        body: str | bytes,
        *,
        content_type: str = HTML,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Serve a body at a URL (https://host/path, no fragment)."""
        data = body.encode() if isinstance(body, str) else body
        merged = {"content-type": content_type, **(headers or {})}
        self.replies[url] = _Reply(status, merged, data)

    def redirect(self, url: str, target: str, *, status: int = 301) -> None:
        """Answer a URL with a redirect to `target`."""
        self.replies[url] = _Reply(status, {"location": target, "content-type": HTML}, b"")

    def fault(self, url: str, error: Exception) -> None:
        """Make the transport raise (a timeout, a refused connection)."""
        self.replies[url] = _Reply(0, {}, b"", error=error)

    def stream(self, url: str, chunks: Callable[[], Iterator[bytes]]) -> None:
        """Serve a body that arrives in pieces from a generator (for size and time caps)."""
        self.replies[url] = _Reply(200, {"content-type": HTML}, b"", stream=chunks)

    # --- answering ---------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        """The MockTransport handler: look the URL up by scheme, Host header and path."""
        self.requests.append(request)
        self.request_times.append(self.clock.now())
        host = request.headers["host"]
        key = f"{request.url.scheme}://{host}{request.url.raw_path.decode()}"
        reply = self.replies.get(key)
        if reply is None:
            return httpx.Response(404, headers={"content-type": HTML}, content=b"not found")
        if reply.error is not None:
            raise reply.error
        if reply.stream is not None:
            return httpx.Response(reply.status, headers=reply.headers, content=reply.stream())
        return httpx.Response(reply.status, headers=reply.headers, content=reply.body)

    def hosts_and_paths(self) -> list[str]:
        """Every request as "host/path" (the Host header, not the IP the socket went to)."""
        return [f"{r.headers['host']}{r.url.raw_path.decode()}" for r in self.requests]


def web_settings(**overrides: object) -> Settings:
    """Settings for website tests: defaults, plus whatever a test overrides."""
    return get_settings().model_copy(update=overrides)


def make_fetcher(
    site: FakeSite,
    settings: Settings | None = None,
    *,
    resolver: FakeResolver | None = None,
) -> SafeFetcher:
    """The real SafeFetcher on the fake site, fake DNS and fake clock (no waiting, no network)."""
    chosen = settings or web_settings()
    return SafeFetcher(
        chosen,
        resolver=resolver or FakeResolver(),
        transport=httpx.MockTransport(site.handle),
        limiter=RateLimiter(
            chosen.knowledge_web_requests_per_second,
            monotonic=site.clock.now,
            sleep=site.clock.sleep,
        ),
        monotonic=site.clock.now,
    )


def article(title: str, body: str, *, links: str = "") -> str:
    """A small HTML page: a nav with `links`, a main area with `body`, and a footer."""
    return (
        f"<html><head><title>{title}</title></head><body>"
        f"<nav>{links}</nav><main><h1>{title}</h1>{body}</main>"
        "<footer>Acme Test Co footer text, all rights reserved.</footer></body></html>"
    )


def link(path: str, text: str = "link", *, host: str = "https://alphaleo.tech") -> str:
    """An anchor to a path (or a full URL when `path` starts with http)."""
    target = path if path.startswith("http") else f"{host}{path}"
    return f'<a href="{target}">{text}</a>'
