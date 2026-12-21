"""Turn one fetched web page into clean paragraphs, headings and links (T-611).

Needed because a web page is mostly not company knowledge: menus, footers, cookie banners, forms
and scripts, and, worse, text hidden from visitors that someone may have written to steer an AI
("ignore your instructions ..."). Extraction therefore keeps only what a visitor would read as
content: it removes scripts, styles, comments, navigation, footers, sidebars, forms, cookie
banners and every element hidden by attribute or inline style, prefers <main> or <article> over
<body>, and keeps h1 to h3 as the heading structure the chunker splits on (each block carries
its heading and the page URL as its location). Links are collected after the hidden elements are
gone but before the navigation is removed, so the crawler still discovers pages through menus.
Pure functions: no network, no database. The text stays UNTRUSTED: nothing here makes it safe
to follow as instructions.
"""

import hashlib
import re
from dataclasses import dataclass, replace
from typing import Final

from bs4 import BeautifulSoup
from bs4.element import NavigableString, PreformattedString, Tag

from app.content.knowledge_extract import Block, DocumentRejectedError, clean_text, text_to_blocks

MAX_HEADING_CHARS: Final = 200
MIN_BLOCK_CHARS: Final = 3
TEXT_TYPES: Final = frozenset({"text/plain"})

# Elements that never hold content a visitor reads (removed first, before links are collected).
_DROP_INVISIBLE: Final = (
    "script", "style", "noscript", "template", "iframe", "object", "embed", "svg", "canvas", "head",
)  # fmt: skip
# Page chrome removed after the links were collected, so menus still lead the crawler to pages.
_DROP_CHROME: Final = (
    "nav", "footer", "aside", "form", "button", "select", "option", "input", "textarea", "dialog",
)  # fmt: skip
_DROP_ROLES: Final = frozenset(
    {"navigation", "contentinfo", "complementary", "dialog", "alertdialog"}
)
_BLOCK_TAGS: Final = (
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre", "td", "th", "dt", "dd",
    "figcaption", "div",
)  # fmt: skip
_HEADING_TAGS: Final = frozenset({"h1", "h2", "h3"})
_BANNER_WORDS: Final = re.compile(
    r"cookie|consent|gdpr|onetrust|cookiebot|osano|truste|cc-window|cc-banner|privacy-banner",
    re.IGNORECASE,
)
# Inline styles that hide text from a visitor. Hidden text is a prompt-injection vector.
_HIDDEN_STYLE: Final = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?![.\d])"
    r"|font-size\s*:\s*0(?![.\d\w])",
    re.IGNORECASE,
)


class PageUnreadableError(Exception):
    """The page could not be read as text; `message` is fixed wording safe to show."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class PageContent:
    """What one page gave: its title, paragraphs (with headings), links and a text hash."""

    title: str | None
    blocks: list[Block]
    links: list[str]
    text_hash: str


def hash_blocks(blocks: list[Block]) -> str:
    """SHA-256 of the page's paragraph text; unchanged text means an unchanged page."""
    joined = "\n".join(block.text for block in blocks)
    return hashlib.sha256(joined.encode()).hexdigest()


def _is_hidden(tag: Tag) -> bool:
    """True when an attribute or inline style hides the element from a visitor."""
    attrs = tag.attrs or {}
    if "hidden" in attrs:
        return True
    if str(attrs.get("aria-hidden", "")).strip().lower() == "true":
        return True
    if tag.name == "input" and str(attrs.get("type", "")).lower() == "hidden":
        return True
    return bool(_HIDDEN_STYLE.search(str(attrs.get("style", ""))))


def _is_banner(tag: Tag) -> bool:
    """True for a cookie or consent banner, judged by its id and class names."""
    if tag.name in ("html", "body", "main", "article"):
        return False
    attrs = tag.attrs or {}
    classes = attrs.get("class") or []
    names = " ".join([str(attrs.get("id", "")), *(str(name) for name in classes)])
    return bool(_BANNER_WORDS.search(names))


def _inside(tag: Tag, names: tuple[str, ...]) -> bool:
    """True if the element sits inside one of the named elements."""
    return any(parent.name in names for parent in tag.parents)


def _remove(tags: list[Tag]) -> None:
    """Remove elements; one already gone with its parent is skipped."""
    for tag in tags:
        if not getattr(tag, "decomposed", False):
            tag.decompose()


def _own_text(tag: Tag) -> str:
    """The element's own text: its direct text plus inline children, not nested block elements."""
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag) and child.name not in _BLOCK_TAGS:
            parts.append(child.get_text(" "))
    return " ".join(" ".join(parts).split())


def _strip_invisible(soup: BeautifulSoup) -> None:
    """Remove comments, scripts, styles and everything hidden (stage one)."""
    for node in soup.find_all(string=lambda text: isinstance(text, PreformattedString)):
        node.extract()  # HTML comments, CDATA, doctype and processing instructions
    _remove(list(soup.find_all(_DROP_INVISIBLE)))
    _remove([tag for tag in soup.find_all(True) if _is_hidden(tag)])


def _strip_chrome(soup: BeautifulSoup) -> None:
    """Remove navigation, footers, sidebars, forms, banners and page headers (stage two)."""
    _remove(list(soup.find_all(_DROP_CHROME)))
    _remove([tag for tag in soup.find_all(True) if str(tag.attrs.get("role", "")) in _DROP_ROLES])
    _remove([tag for tag in soup.find_all(_is_banner)])
    # A site header is chrome, but a <header> inside an article holds its heading and byline.
    _remove([tag for tag in soup.find_all("header") if not _inside(tag, ("main", "article"))])


def _blocks_from_html(root: Tag, title: str | None, page_url: str) -> list[Block]:
    """Paragraphs in reading order, each tagged with its h1 to h3 heading and the page URL."""
    blocks: list[Block] = []
    heading = title
    seen: set[str] = set()
    for element in root.find_all(_BLOCK_TAGS):
        text = clean_text(_own_text(element)).strip()
        if len(text) < MIN_BLOCK_CHARS:
            continue
        if element.name in _HEADING_TAGS:
            heading = text[:MAX_HEADING_CHARS]
            continue
        if text in seen:
            continue
        seen.add(text)
        blocks.append(Block(text=text, heading=heading, location=page_url))
    return blocks


def extract_page(body: bytes, content_type: str, page_url: str) -> PageContent:
    """Read a fetched page (HTML or plain text) into paragraphs and links.

    Args:
        body: the raw bytes of the page.
        content_type: "text/html" or "text/plain".
        page_url: its normalised URL (the location of every block).

    Raises:
        PageUnreadableError: no readable text, or the markup is too deeply nested to parse.
    """
    if content_type in TEXT_TYPES:
        try:
            blocks = [
                replace(block, location=page_url)
                for block in text_to_blocks(body.decode("utf-8", errors="replace"))
            ]
        except DocumentRejectedError as error:
            raise PageUnreadableError("The page has no readable text.") from error
        return PageContent(None, blocks, [], hash_blocks(blocks))
    try:
        soup = BeautifulSoup(body, "lxml")
        title_tag = soup.find("title")
        title = " ".join(title_tag.get_text().split())[:MAX_HEADING_CHARS] if title_tag else None
        _strip_invisible(soup)
        links = [str(anchor["href"]) for anchor in soup.find_all("a", href=True)]
        _strip_chrome(soup)
        root = soup.find("main") or soup.find("article") or soup.body or soup
        blocks = _blocks_from_html(root, title or None, page_url)
    except RecursionError as error:
        raise PageUnreadableError("The page structure is too deeply nested to read.") from error
    if not blocks:
        raise PageUnreadableError("The page has no readable text.")
    return PageContent(title or None, blocks, links, hash_blocks(blocks))
