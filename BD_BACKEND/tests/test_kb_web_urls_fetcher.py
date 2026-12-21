"""Tests for the website import's URL rules and the safe fetcher, with no real network (T-611).

Needed because the crawler must never be tricked into calling an internal service (SSRF) or
leaving the allowed domains. Covers: the address rules (private, loopback, link-local, metadata,
IPv4-mapped and odd IP spellings, userinfo tricks, schemes, ports), the allow-list, the same
checks on every redirect hop and on the final host, DNS answers that point at private addresses,
connecting to the checked IP with the real Host and TLS name, size, time and redirect limits,
content-type filtering, no cookies, and the global request rate. The site is a MockTransport, DNS a
fake resolver and the clock a fake, so nothing here touches a network or waits.
"""

import itertools
from collections.abc import Iterator

import httpx
import pytest
from knowledge_web import (
    PUBLIC_IP,
    FakeResolver,
    FakeSite,
    make_fetcher,
    web_settings,
)

from app.content.knowledge_fetcher import (
    HTML_TYPES,
    FetchFailedError,
    FetchSkippedError,
)
from app.content.knowledge_urls import (
    UrlRejectedError,
    check_url,
    is_junk_url,
    is_public_address,
    junk_reason,
    normalise_url,
    resolve_public,
)

DOMAINS = ("alphaleo.tech",)
START = "https://alphaleo.tech/"


# --- Address rules -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://10.0.0.5/admin",
        "http://192.168.1.10/",
        "http://172.16.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://2130706433/",  # 127.0.0.1 written as one decimal number
        "http://0x7f000001/",  # the same in hex
        "http://0x7f.1/",
        "http://0177.0.0.1/",  # the same in octal
        "http://127.1/",
        "http://alphaleo.tech@evil.com/",  # the real host is evil.com
        "https://evil.com@alphaleo.tech/",  # credentials in the URL, even for an allowed host
        "https://user:secret@alphaleo.tech/",
        "http://alphaleo.tech.evil.com/",
        "https://evilalphaleo.tech/",
        "https://alphaleo.tech\\@evil.com/",
        "https://alphaleo.tech%00.evil.com/",
        "ftp://alphaleo.tech/",
        "file:///etc/passwd",
        "gopher://alphaleo.tech/",
        "javascript:alert(1)",
        "https://alphaleo.tech:8443/",
        "http://alphaleo.tech:22/",
        "https://alphaleo.tech:0/",
        "",
        "not a url",
    ],
)
def test_forbidden_start_urls_are_refused(url: str) -> None:
    """Private, loopback, IP-literal, userinfo, off-list, odd-scheme and odd-port URLs raise."""
    with pytest.raises(UrlRejectedError):
        check_url(url, DOMAINS)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://alphaleo.tech", "https://alphaleo.tech/"),
        ("HTTPS://WWW.AlphaLeo.Tech/About/", "https://www.alphaleo.tech/About"),
        ("http://alphaleo.tech:80/a?utm_source=x&b=2&a=1#top", "http://alphaleo.tech/a?a=1&b=2"),
        ("https://blog.alphaleo.tech:443/x", "https://blog.alphaleo.tech/x"),
        ("https://alphaleo.tech/a/../b//c/", "https://alphaleo.tech/b/c"),
    ],
)
def test_allowed_urls_are_normalised(url: str, expected: str) -> None:
    """Subdomains and ports 80/443 pass; fragments, tracking and trailing slashes are dropped."""
    assert check_url(url, DOMAINS).url == expected


def test_a_domain_must_be_on_the_allow_list_exactly_or_as_a_subdomain() -> None:
    """Only the listed domain and its subdomains pass; look-alike names do not."""
    assert check_url("https://sub.alphaleo.tech/", DOMAINS).domain == "alphaleo.tech"
    with pytest.raises(UrlRejectedError):
        check_url("https://example.com/", DOMAINS)
    both = ("example.com", "alphaleo.tech")
    assert check_url("https://example.com/", both).domain == "example.com"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "127.9.9.9", "10.1.2.3", "172.16.5.5", "172.31.255.255", "192.168.0.1",
        "169.254.169.254", "169.254.170.2", "100.100.100.200", "100.64.0.1", "0.0.0.0",
        "224.0.0.1", "239.255.255.250", "240.0.0.1", "255.255.255.255", "198.18.0.1",
        "::1", "::", "fe80::1", "fc00::1", "fd00:ec2::254", "ff02::1", "2001:db8::1",
        "::ffff:127.0.0.1", "::ffff:7f00:1", "::ffff:10.0.0.1", "::ffff:a9fe:a9fe",
        "64:ff9b::7f00:1", "2002:7f00:1::", "not-an-ip",
    ],
)  # fmt: skip
def test_non_public_addresses_are_not_public(address: str) -> None:
    """Private, loopback, link-local, metadata, multicast, reserved and mapped forms are refused."""
    assert not is_public_address(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.216.34", "2606:4700:4700::1111"])
def test_ordinary_internet_addresses_are_public(address: str) -> None:
    """Normal public IPv4 and IPv6 addresses pass."""
    assert is_public_address(address)


def test_every_resolved_address_must_be_public() -> None:
    """A name that also points at a private address is refused, not just the first answer."""
    mixed = FakeResolver({"alphaleo.tech": [PUBLIC_IP, "10.0.0.5"]})
    with pytest.raises(UrlRejectedError):
        resolve_public("alphaleo.tech", mixed)
    assert resolve_public("alphaleo.tech", FakeResolver()) == [PUBLIC_IP]


def test_a_name_that_does_not_resolve_is_refused() -> None:
    """An empty DNS answer raises the fixed 'could not be resolved' message."""
    with pytest.raises(UrlRejectedError):
        resolve_public("alphaleo.tech", lambda _host: [])


def test_the_allowed_domains_setting_is_parsed_cleanly() -> None:
    """Comma-separated domains are lower-cased, trimmed and stripped of dots and blanks."""
    settings = web_settings(knowledge_web_allowed_domains=" Alphaleo.TECH, .example.com. ,, ")
    assert settings.knowledge_web_domains == ("alphaleo.tech", "example.com")


@pytest.mark.parametrize(
    "url",
    [
        "https://alphaleo.tech/login",
        "https://alphaleo.tech/cart/items",
        "https://alphaleo.tech/tag/salesforce",
        "https://alphaleo.tech/category/news",
        "https://alphaleo.tech/blog?s=crm",
        "https://alphaleo.tech/files/brochure.pdf",
        "https://alphaleo.tech/img/logo.PNG",
        "https://alphaleo.tech/downloads/x",
    ],
)
def test_junk_and_file_urls_are_skipped_with_a_reason(url: str) -> None:
    """Login, cart, search, tag, category, download and file URLs have a recorded skip reason."""
    assert is_junk_url(url)
    assert junk_reason(url)


def test_ordinary_pages_are_not_junk() -> None:
    """A normal content page has no skip reason."""
    assert junk_reason("https://alphaleo.tech/case-studies/acme") is None


# --- The safe fetcher --------------------------------------------------------------------


def _site_with_home(body: str = "<p>Hello</p>") -> FakeSite:
    """A site whose home page answers."""
    site = FakeSite()
    site.page(START, body)
    return site


def test_the_fetcher_connects_to_the_checked_ip_with_the_real_host_and_tls_name() -> None:
    """The socket goes to the resolved IP; Host and SNI carry the real name (no second DNS)."""
    site = _site_with_home()
    resolver = FakeResolver()
    fetcher = make_fetcher(site, resolver=resolver)

    response = fetcher.fetch(START)

    request = site.requests[0]
    assert response.status == 200
    assert request.url.host == PUBLIC_IP
    assert request.headers["host"] == "alphaleo.tech"
    assert request.extensions["sni_hostname"] == "alphaleo.tech"
    assert resolver.calls == ["alphaleo.tech"]  # resolved once; the connection did not resolve


def test_the_fetcher_identifies_itself_and_sends_no_cookies_or_credentials() -> None:
    """The bot says who it is; a Set-Cookie is never sent back and no auth header is added."""
    site = FakeSite()
    site.page(START, "<p>Hello</p>", headers={"set-cookie": "session=abc"})
    site.page("https://alphaleo.tech/two", "<p>Two</p>")
    fetcher = make_fetcher(site)

    fetcher.fetch(START)
    fetcher.fetch("https://alphaleo.tech/two")

    for request in site.requests:
        assert request.headers["user-agent"].startswith("AlphaleoKnowledgeBot/")
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers


def test_a_dns_answer_pointing_at_a_private_address_is_refused_before_any_request() -> None:
    """DNS rebinding or a bad record: the name resolves to 10.x, so no request is made at all."""
    site = _site_with_home()
    fetcher = make_fetcher(site, resolver=FakeResolver({"alphaleo.tech": ["10.0.0.5"]}))

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START)

    assert site.requests == []


def test_a_redirect_to_a_private_ip_is_refused_and_never_followed() -> None:
    """A 301 to the metadata address stops at that hop; only the first request was made."""
    site = FakeSite()
    site.redirect(START, "http://169.254.169.254/latest/meta-data/")
    fetcher = make_fetcher(site)

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START)

    assert len(site.requests) == 1


def test_a_redirect_to_a_name_that_resolves_privately_is_refused() -> None:
    """Every hop is resolved again: an allowed name that points at 192.168.x stops the chain."""
    site = FakeSite()
    site.redirect(START, "https://internal.alphaleo.tech/")
    resolver = FakeResolver({"internal.alphaleo.tech": ["192.168.0.9"]})
    fetcher = make_fetcher(site, resolver=resolver)

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START)

    assert len(site.requests) == 1


def test_a_redirect_off_the_allow_list_is_refused() -> None:
    """A redirect to another domain is never followed (the other host is never contacted)."""
    site = FakeSite()
    site.redirect(START, "https://evil.example.com/landing")
    site.page("https://evil.example.com/landing", "<p>evil</p>")
    fetcher = make_fetcher(site)

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START)

    assert site.hosts_and_paths() == ["alphaleo.tech/"]


@pytest.mark.parametrize(
    "target",
    [
        "ftp://alphaleo.tech/file",
        "https://alphaleo.tech:8443/x",
        "https://alphaleo.tech@evil.com/",
        "https://user:pw@alphaleo.tech/",
        "http://127.0.0.1/",
        "http://2130706433/",
    ],
)
def test_odd_redirect_targets_are_refused(target: str) -> None:
    """Redirects to other schemes, ports, credentials and IP spellings are refused."""
    site = FakeSite()
    site.redirect(START, target)
    fetcher = make_fetcher(site)

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START)

    assert len(site.requests) == 1


def test_a_redirect_within_the_allowed_domain_is_followed_and_reported() -> None:
    """A normal redirect to a subdomain works; the final URL and the hop are reported."""
    site = FakeSite()
    site.redirect(START, "https://www.alphaleo.tech/home")
    site.page("https://www.alphaleo.tech/home", "<p>Home</p>")
    fetcher = make_fetcher(site)

    response = fetcher.fetch(START)

    assert response.url == "https://www.alphaleo.tech/home"
    assert response.redirects == ("https://www.alphaleo.tech/home",)


def test_too_many_redirects_stop_the_fetch() -> None:
    """A chain longer than KNOWLEDGE_WEB_MAX_REDIRECTS is refused instead of followed forever."""
    site = FakeSite()
    for number in range(10):
        site.redirect(f"https://alphaleo.tech/r{number}", f"https://alphaleo.tech/r{number + 1}")
    fetcher = make_fetcher(site, web_settings(knowledge_web_max_redirects=3))

    with pytest.raises(FetchSkippedError):
        fetcher.fetch("https://alphaleo.tech/r0")

    assert len(site.requests) == 4  # the first request plus three redirects


def test_a_redirect_without_a_target_fails() -> None:
    """A 302 with no Location header is a failed fetch."""
    site = FakeSite()
    site.page(START, "", status=302)
    fetcher = make_fetcher(site)

    with pytest.raises(FetchFailedError):
        fetcher.fetch(START)


@pytest.mark.parametrize("content_type", ["application/pdf", "image/png", "application/json"])
def test_only_html_and_plain_text_are_read(content_type: str) -> None:
    """Other content types are skipped with a reason and their body is not read."""
    site = FakeSite()
    site.page(START, b"%PDF-1.4 binary", content_type=content_type)
    fetcher = make_fetcher(site)

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START, accept=HTML_TYPES)


def test_plain_text_is_accepted() -> None:
    """text/plain is read like HTML."""
    site = FakeSite()
    site.page(START, "Acme Test Co plain text.", content_type="text/plain; charset=utf-8")

    assert make_fetcher(site).fetch(START).content_type == "text/plain"


def test_a_declared_oversized_page_is_refused() -> None:
    """A Content-Length over the cap is refused before the body is read."""
    site = FakeSite()
    site.page(START, "x" * 100, headers={"content-length": "999999999"})
    fetcher = make_fetcher(site, web_settings(knowledge_web_max_page_bytes=1000))

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START)


def test_a_streamed_body_stops_at_the_size_cap_without_a_content_length() -> None:
    """A body of unknown length is cut off at the cap; the fetch does not buffer it all."""
    sent: list[int] = []

    def chunks() -> Iterator[bytes]:
        for number in itertools.count():
            sent.append(number)
            yield b"y" * 400

    site = FakeSite()
    site.stream(START, chunks)
    fetcher = make_fetcher(site, web_settings(knowledge_web_max_page_bytes=1000))

    with pytest.raises(FetchSkippedError):
        fetcher.fetch(START)

    assert len(sent) <= 4  # it stopped reading soon after the cap, not after an endless body


def test_a_page_that_arrives_too_slowly_fails_with_a_timeout() -> None:
    """A body that takes longer than the per-page timeout in total is abandoned."""
    site = FakeSite()

    def slow() -> Iterator[bytes]:
        for _ in range(5):
            site.clock.advance(6.0)  # six fake seconds per piece
            yield b"<p>slow</p>"

    site.stream(START, slow)
    fetcher = make_fetcher(site, web_settings(knowledge_web_timeout_seconds=10))

    with pytest.raises(FetchFailedError):
        fetcher.fetch(START)


@pytest.mark.parametrize(
    "error", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.ConnectError("c")]
)
def test_timeouts_and_connection_errors_become_failed_fetches(error: Exception) -> None:
    """Network errors surface as FetchFailedError with fixed wording, never the raw message."""
    site = FakeSite()
    site.fault(START, error)

    with pytest.raises(FetchFailedError) as caught:
        make_fetcher(site).fetch(START)

    assert "alphaleo" not in caught.value.reason


def test_error_statuses_fail_with_their_status() -> None:
    """A 404 or 500 raises FetchFailedError carrying the status for the crawler to use."""
    site = FakeSite()
    site.page(START, "gone", status=404)

    with pytest.raises(FetchFailedError) as caught:
        make_fetcher(site).fetch(START)

    assert caught.value.status == 404


def test_requests_keep_at_least_one_second_apart() -> None:
    """The global rate of one request per second is kept (on the fake clock)."""
    site = FakeSite()
    for number in range(4):
        site.page(f"https://alphaleo.tech/p{number}", "<p>x</p>")
    fetcher = make_fetcher(site)

    for number in range(4):
        fetcher.fetch(f"https://alphaleo.tech/p{number}")

    gaps = [b - a for a, b in itertools.pairwise(site.request_times)]
    assert all(gap >= 1.0 - 1e-9 for gap in gaps)


def test_normalise_url_rejects_unusable_text() -> None:
    """Control characters, spaces and backslashes are refused outright."""
    for bad in ("https://alphaleo.tech/a b", "https://alphaleo.tech/\x00", "https://a.tech\\x"):
        with pytest.raises(UrlRejectedError):
            normalise_url(bad)


# --- Redirects are followed exactly as the server gives them (T-620) ----------------------------


def _paths(site: FakeSite) -> list[str]:
    """Every request the fake site saw, as "host/path" exactly as it was asked for."""
    return site.hosts_and_paths()


def test_a_trailing_slash_redirect_is_followed_to_the_exact_address_and_fetched_once() -> None:
    """/blog -> /blog/ -> 200: two requests, the second to /blog/ (never /blog again)."""
    site = FakeSite()
    site.redirect("https://alphaleo.tech/blog", "https://alphaleo.tech/blog/")
    site.page("https://alphaleo.tech/blog/", "<p>Blog</p>")
    fetcher = make_fetcher(site)

    response = fetcher.fetch("https://alphaleo.tech/blog")

    assert _paths(site) == ["alphaleo.tech/blog", "alphaleo.tech/blog/"]
    assert response.url == "https://alphaleo.tech/blog/"
    assert response.status == 200


def test_a_redirect_that_removes_the_trailing_slash_is_followed_too() -> None:
    """/docs/ -> /docs works just as well: the target is requested as given."""
    site = FakeSite()
    site.redirect("https://alphaleo.tech/docs/", "https://alphaleo.tech/docs")
    site.page("https://alphaleo.tech/docs", "<p>Docs</p>")

    response = make_fetcher(site).fetch("https://alphaleo.tech/docs/")

    assert _paths(site) == ["alphaleo.tech/docs/", "alphaleo.tech/docs"]
    assert response.url == "https://alphaleo.tech/docs"


def test_a_relative_location_is_resolved_against_the_current_address() -> None:
    """A relative Location ("/blog/") is joined to the requested URL and kept exactly."""
    site = FakeSite()
    site.redirect("https://alphaleo.tech/blog", "/blog/")
    site.page("https://alphaleo.tech/blog/", "<p>Blog</p>")

    response = make_fetcher(site).fetch("https://alphaleo.tech/blog")

    assert response.url == "https://alphaleo.tech/blog/"


def test_a_path_case_fix_redirect_keeps_the_case_of_the_target() -> None:
    """/About -> /about: both are requested with their own case."""
    site = FakeSite()
    site.redirect("https://alphaleo.tech/About", "https://alphaleo.tech/about")
    site.page("https://alphaleo.tech/about", "<p>About</p>")

    response = make_fetcher(site).fetch("https://alphaleo.tech/About")

    assert _paths(site) == ["alphaleo.tech/About", "alphaleo.tech/about"]
    assert response.url == "https://alphaleo.tech/about"


def test_http_to_https_is_followed() -> None:
    """A redirect from http to https on the same host works."""
    site = FakeSite()
    site.redirect("http://alphaleo.tech/", "https://alphaleo.tech/")
    site.page(START, "<p>Home</p>")

    response = make_fetcher(site).fetch("http://alphaleo.tech/")

    assert response.url == START


def test_apex_to_www_and_back_are_followed() -> None:
    """alphaleo.tech -> www.alphaleo.tech and www -> apex are both within the allowed domain."""
    site = FakeSite()
    site.redirect("https://alphaleo.tech/a", "https://www.alphaleo.tech/a")
    site.page("https://www.alphaleo.tech/a", "<p>A</p>")
    site.redirect("https://www.alphaleo.tech/b", "https://alphaleo.tech/b")
    site.page("https://alphaleo.tech/b", "<p>B</p>")
    fetcher = make_fetcher(site)

    assert fetcher.fetch("https://alphaleo.tech/a").url == "https://www.alphaleo.tech/a"
    assert fetcher.fetch("https://www.alphaleo.tech/b").url == "https://alphaleo.tech/b"


def test_a_real_redirect_loop_is_stopped_and_says_where_without_the_query() -> None:
    """A -> B -> A stops with a clear reason naming host and path only, never the query string."""
    site = FakeSite()
    site.redirect("https://alphaleo.tech/a?token=secret", "https://alphaleo.tech/b")
    site.redirect("https://alphaleo.tech/b", "https://alphaleo.tech/a?token=secret")
    fetcher = make_fetcher(site)

    with pytest.raises(FetchSkippedError) as caught:
        fetcher.fetch("https://alphaleo.tech/a?token=secret")

    assert caught.value.reason == "Too many redirects (stopped at alphaleo.tech/a)."
    assert "secret" not in caught.value.reason
    assert len(site.requests) == 2  # the loop is recognised, not followed to the limit


def test_the_redirect_limit_message_names_where_a_long_chain_stopped() -> None:
    """A chain longer than the limit says at which host and path it stopped."""
    site = FakeSite()
    for number in range(10):
        site.redirect(f"https://alphaleo.tech/r{number}", f"https://alphaleo.tech/r{number + 1}")
    fetcher = make_fetcher(site, web_settings(knowledge_web_max_redirects=3))

    with pytest.raises(FetchSkippedError) as caught:
        fetcher.fetch("https://alphaleo.tech/r0")

    assert caught.value.reason == "Too many redirects (stopped at alphaleo.tech/r4)."


def test_the_redirect_counter_belongs_to_one_fetch_and_starts_again_for_the_next() -> None:
    """With a limit of 1 redirect, two different pages that each redirect once both succeed."""
    site = FakeSite()
    for name in ("one", "two"):
        site.redirect(f"https://alphaleo.tech/{name}", f"https://alphaleo.tech/{name}/")
        site.page(f"https://alphaleo.tech/{name}/", f"<p>{name}</p>")
    fetcher = make_fetcher(site, web_settings(knowledge_web_max_redirects=1))

    assert fetcher.fetch("https://alphaleo.tech/one").status == 200
    assert fetcher.fetch("https://alphaleo.tech/two").status == 200


def test_a_redirect_off_the_allow_list_and_one_to_a_private_ip_are_still_refused() -> None:
    """Both refusals stay (every address rule is unchanged), after one request."""
    for target in ("https://evil.example.com/blog/", "http://10.0.0.5/blog/"):
        site = FakeSite()
        site.redirect("https://alphaleo.tech/blog", target)
        site.page(target, "<p>never read</p>")

        with pytest.raises(FetchSkippedError):
            make_fetcher(site).fetch("https://alphaleo.tech/blog")

        assert _paths(site) == ["alphaleo.tech/blog"]


def test_check_url_keeps_the_exact_address_apart_from_the_normalised_key() -> None:
    """exact_url keeps the slash, the case and the query; url is the dedupe form."""
    checked = check_url("https://Alphaleo.tech/Blog/?b=1&a=2#top", DOMAINS)

    assert checked.exact_url == "https://alphaleo.tech/Blog/?b=1&a=2"
    assert checked.url == "https://alphaleo.tech/Blog?a=2&b=1"
    assert check_url("/blog/", DOMAINS, base="https://alphaleo.tech/x").exact_url == (
        "https://alphaleo.tech/blog/"
    )
