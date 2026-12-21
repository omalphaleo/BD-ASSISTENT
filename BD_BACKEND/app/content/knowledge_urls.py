"""URL rules for the website import: parsing, the domain allow-list, address checks, junk paths.

Needed because the crawler follows addresses that an admin typed or that a web page contains, and
the server must never be tricked into calling something it should not (SSRF). Everything that
decides whether an address may be visited lives here, as pure functions plus one injectable DNS
resolver, so it is tested without a network and used the same way by the API (before queueing) and
by the fetcher (on every request and every redirect hop). Rules (T-611): http and https only; ports
80 and 443 only; no user name or password in the URL; the host must be a name under an allowed
domain (never an IP address in any spelling); every address the name resolves to must be public
(no private, loopback, link-local, multicast, reserved or cloud-metadata address).
"""

import ipaddress
import posixpath
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({80, 443})
DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_URL_CHARS = 2000

# Cloud metadata endpoints, refused by name as well as by the generic rules below (belt and braces).
METADATA_ADDRESSES = frozenset(
    {"169.254.169.254", "169.254.170.2", "100.100.100.200", "192.0.0.192", "fd00:ec2::254"}
)

# Addresses are checked as text so a resolver can be faked in tests.
Resolver = Callable[[str], list[str]]

_FORBIDDEN_URL_CHARACTERS = re.compile(r"[\x00-\x20\x7f\\]")
_HOST_CHARACTERS = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
_TRACKING_PARAMETERS = frozenset(
    {"fbclid", "gclid", "dclid", "msclkid", "yclid", "mc_cid", "mc_eid", "igshid", "ref", "_ga"}
)
_TRACKING_PREFIXES = ("utm_",)

# Path segments of pages that carry no company knowledge (login, cart, search, tag lists ...).
_JUNK_SEGMENTS = frozenset(
    {
        "login", "log-in", "logout", "signin", "sign-in", "signup", "sign-up", "register",
        "cart", "basket", "checkout", "account", "my-account", "wp-admin", "wp-login.php",
        "wp-json", "feed", "rss", "search", "tag", "tags", "category", "categories",
        "author", "cdn-cgi", "download", "downloads",
    }
)  # fmt: skip
_JUNK_QUERY_KEYS = frozenset({"s", "q", "search", "query", "replytocom"})
_JUNK_EXTENSIONS = frozenset(
    {
        "pdf", "jpg", "jpeg", "png", "gif", "svg", "webp", "ico", "bmp", "zip", "gz", "tar",
        "rar", "7z", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "mp3", "mp4", "mov", "avi",
        "wmv", "css", "js", "json", "xml", "woff", "woff2", "ttf", "eot", "exe", "dmg",
    }
)  # fmt: skip


class UrlRejectedError(Exception):
    """An address may not be visited; `message` is fixed wording that is safe to show."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class CheckedUrl:
    """A URL that passed the syntax and allow-list checks (no DNS yet)."""

    url: str  # normalised: ONLY for dedupe keys and stored page keys, never requested (T-620)
    scheme: str
    host: str
    port: int
    domain: str  # the allow-list entry the host belongs to
    # The address exactly as given (resolved against the base, fragment dropped, host lower-cased):
    # path, trailing slash, case and query untouched. This is what is requested and what a redirect
    # is followed to, so /blog -> /blog/ can never loop (T-620).
    exact_url: str = ""


def system_resolver(host: str) -> list[str]:
    """Resolve a host name to its IP addresses with the operating system's resolver.

    Raises:
        UrlRejectedError: the name does not resolve.
    """
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as error:
        raise UrlRejectedError("The website address could not be resolved.") from error
    addresses: list[str] = []
    for info in infos:
        address = str(info[4][0]).split("%", maxsplit=1)[0]  # drop an IPv6 scope id
        if address not in addresses:
            addresses.append(address)
    return addresses


def _is_public_v4(address: ipaddress.IPv4Address) -> bool:
    """True for an ordinary internet IPv4 address."""
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
    )


def is_public_address(text: str) -> bool:
    """True only for an address on the public internet.

    IPv4-mapped (::ffff:a.b.c.d), 6to4, Teredo and NAT64 IPv6 addresses are judged by the IPv4
    address inside them, so 127.0.0.1 cannot be smuggled through an IPv6 spelling.
    """
    try:
        address = ipaddress.ip_address(text.split("%", maxsplit=1)[0])
    except ValueError:
        return False
    if str(address) in METADATA_ADDRESSES:
        return False
    if isinstance(address, ipaddress.IPv4Address):
        return _is_public_v4(address)
    embedded: list[ipaddress.IPv4Address] = []
    if address.ipv4_mapped is not None:
        embedded.append(address.ipv4_mapped)
    if address.sixtofour is not None:
        embedded.append(address.sixtofour)
    if address.teredo is not None:
        embedded.extend(address.teredo)
    if address in ipaddress.ip_network("64:ff9b::/96"):  # NAT64: the last 32 bits are IPv4
        embedded.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    if any(not _is_public_v4(inner) for inner in embedded):
        return False
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or address.is_site_local
        or not address.is_global
    )


def domain_for_host(host: str, allowed_domains: tuple[str, ...]) -> str | None:
    """The allow-list entry this host is (or is a subdomain of), or None."""
    for domain in allowed_domains:
        if host == domain or host.endswith(f".{domain}"):
            return domain
    return None


def _looks_like_ip(host: str) -> bool:
    """True for an IP address in any spelling: IPv6, dotted, decimal, octal or hex."""
    if ":" in host:
        return True
    try:
        socket.inet_aton(host)  # accepts 2130706433, 0x7f.1, 0177.0.0.1 ...
    except OSError:
        return False
    return True


def _clean_host(raw_host: str) -> str:
    """Lower-case ASCII (IDNA) form of a host name.

    Raises:
        UrlRejectedError: the host has characters a host name cannot have.
    """
    host = raw_host.strip().rstrip(".").lower()
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise UrlRejectedError("The website address is not valid.") from error
    if not host or not _HOST_CHARACTERS.match(host):
        raise UrlRejectedError("The website address is not valid.")
    return host


def normalise_url(raw: str, base: str | None = None) -> str:
    """The canonical form of a URL: no fragment, no tracking parameters, no trailing slash.

    Used for deduplication (the same page under two spellings is one page) and as the start URL
    hash. Query parameters are sorted. A relative `raw` is resolved against `base`.

    Raises:
        UrlRejectedError: the text is not a usable http(s) URL.
    """
    text = raw.strip()
    if not text or _FORBIDDEN_URL_CHARACTERS.search(text) or len(text) > MAX_URL_CHARS:
        raise UrlRejectedError("The website address is not valid.")
    try:
        joined = urljoin(base, text) if base else text
        parts = urlsplit(joined)
        port = parts.port
    except ValueError as error:
        raise UrlRejectedError("The website address is not valid.") from error
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        raise UrlRejectedError("Only http and https addresses can be imported.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise UrlRejectedError("Addresses with a user name or password are not allowed.")
    scheme = parts.scheme.lower()
    host = _clean_host(parts.hostname or "")
    # Resolve "." and ".." segments and collapse repeated slashes; "/" stays, other trailing
    # slashes go, so /about and /about/ are one page.
    path = posixpath.normpath(parts.path or "/")
    path = re.sub(r"/{2,}", "/", path)
    path = "/" if path in (".", "") else path
    path = path if path.startswith("/") else f"/{path}"
    pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMETERS
        and not key.lower().startswith(_TRACKING_PREFIXES)
    ]
    query = urlencode(sorted(pairs))
    netloc = host if port in (None, DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    normalised = f"{scheme}://{netloc}{path}" + (f"?{query}" if query else "")
    if len(normalised) > MAX_URL_CHARS:
        raise UrlRejectedError("The website address is too long.")
    return normalised


def check_url(raw: str, allowed_domains: tuple[str, ...], *, base: str | None = None) -> CheckedUrl:
    """Syntax, scheme, port, credentials and allow-list checks (no DNS lookup).

    Raises:
        UrlRejectedError: the address may not be visited; the message says why in plain words.
    """
    url = normalise_url(raw, base)
    parts = urlsplit(url)
    given = urlsplit(urljoin(base, raw.strip()) if base else raw.strip())
    exact_url = (
        f"{parts.scheme}://{parts.netloc}{given.path or '/'}"
        + (f"?{given.query}" if given.query else "")
    )
    host = parts.hostname or ""
    port = parts.port if parts.port is not None else DEFAULT_PORTS[parts.scheme]
    if port not in ALLOWED_PORTS:
        raise UrlRejectedError("Only the standard web ports 80 and 443 can be imported.")
    if _looks_like_ip(host):
        raise UrlRejectedError("IP addresses cannot be imported; use the website's name.")
    domain = domain_for_host(host, allowed_domains)
    if domain is None:
        raise UrlRejectedError("This website is not on the list of domains that can be imported.")
    return CheckedUrl(
        url=url, scheme=parts.scheme, host=host, port=port, domain=domain, exact_url=exact_url
    )


def resolve_public(host: str, resolver: Resolver) -> list[str]:
    """Resolve a host and require every address to be public; returns the addresses.

    Every address must pass, not just one: a name that also points at a private address is
    refused, because the connection could be made to either.

    Raises:
        UrlRejectedError: the name does not resolve, or any address is not public.
    """
    addresses = resolver(host)
    if not addresses:
        raise UrlRejectedError("The website address could not be resolved.")
    if not all(is_public_address(address) for address in addresses):
        raise UrlRejectedError("This address points to a private or reserved network.")
    return addresses


NOT_HTML_REASON = "Not an HTML page (file, image or download)."
PAGE_TYPE_SKIPPED_REASON = "Page type skipped (login, cart, search, tag or category)."


def junk_reason(url: str) -> str | None:
    """Why a URL is skipped without being fetched (a fixed sentence), or None if it is fine.

    Pages that carry no company knowledge: login, cart, search, tag and category lists, and
    files that are not HTML (PDFs, images, archives, downloads).
    """
    parts = urlsplit(url)
    segments = [segment.lower() for segment in parts.path.split("/") if segment]
    if segments and "." in segments[-1]:
        if segments[-1].rsplit(".", maxsplit=1)[-1] in _JUNK_EXTENSIONS:
            return NOT_HTML_REASON
    if any(segment in _JUNK_SEGMENTS for segment in segments):
        return PAGE_TYPE_SKIPPED_REASON
    keys = {key.lower() for key, _ in parse_qsl(parts.query, keep_blank_values=True)}
    return PAGE_TYPE_SKIPPED_REASON if keys & _JUNK_QUERY_KEYS else None


def is_junk_url(url: str) -> bool:
    """True for a URL that is skipped without being fetched (see `junk_reason`)."""
    return junk_reason(url) is not None
