"""Split extracted document paragraphs into chunks of a useful size (T-607).

Needed because the AI reads a source piece by piece: too small and a proof point loses its
context, too large and it costs more and the model loses focus. Sections (a heading and the
paragraphs under it) are the first split. Short sections are merged to about 600 to 900
characters; long ones are cut on paragraph, then sentence, boundaries to at most 1,200
characters with about 100 characters of overlap, so a sentence at a cut still has its context.
The heading is repeated at the top of each chunk. Pure functions: no database, no AI.
"""

import re
from dataclasses import dataclass

from app.content.knowledge_extract import Block

TARGET_MIN_CHARS = 600
TARGET_MAX_CHARS = 900
HARD_MAX_CHARS = 1200
OVERLAP_CHARS = 100
MAX_LOCATION_CHARS = 255

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
PARAGRAPH_JOIN = "\n\n"


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    """One chunk before it is saved: its text (heading included) and where it came from."""

    text: str
    location: str | None


@dataclass(slots=True)
class _Section:
    """A heading with the paragraphs under it (a new page without a heading starts one too)."""

    heading: str | None
    location: str | None
    paragraphs: list[str]


def _group_sections(blocks: list[Block]) -> list[_Section]:
    """Group consecutive blocks that share a heading and a location (a PDF page)."""
    sections: list[_Section] = []
    for block in blocks:
        last = sections[-1] if sections else None
        if last is not None and last.heading == block.heading and last.location == block.location:
            last.paragraphs.append(block.text)
        else:
            sections.append(_Section(block.heading, block.location, [block.text]))
    return sections


def _hard_split(text: str, limit: int) -> list[str]:
    """Cut text that has no sentence boundary into pieces of at most `limit`, on spaces."""
    pieces: list[str] = []
    rest = text.strip()
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit)
        cut = limit if cut <= 0 else cut
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def _pack_sentences(paragraph: str, limit: int) -> list[str]:
    """Cut one long paragraph into pieces of at most `limit`, on sentence boundaries.

    Sentences are joined back with a space (they were one paragraph); a single sentence longer
    than `limit` is cut on spaces.
    """
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(paragraph):
        for part in _hard_split(sentence, limit) if len(sentence) > limit else [sentence]:
            joined = f"{current} {part}" if current else part
            if len(joined) <= limit:
                current = joined
            else:
                pieces.append(current)
                current = part
    if current:
        pieces.append(current)
    return pieces


def _units(body_paragraphs: list[str], limit: int) -> list[str]:
    """Paragraphs, with any paragraph over `limit` broken into sentence groups."""
    units: list[str] = []
    for paragraph in body_paragraphs:
        units.extend([paragraph] if len(paragraph) <= limit else _pack_sentences(paragraph, limit))
    return units


def _overlap_tail(window: str) -> str:
    """The last ~OVERLAP_CHARS of a window, starting at a word boundary."""
    if len(window) <= OVERLAP_CHARS:
        return window
    tail = window[-OVERLAP_CHARS:]
    space = tail.find(" ")
    return tail[space + 1 :] if space != -1 else tail


def _split_body(paragraphs: list[str], limit: int) -> list[str]:
    """Pack paragraphs into windows of at most `limit` characters, with overlap between them."""
    windows: list[str] = []
    current = ""
    for unit in _units(paragraphs, limit):
        joined = f"{current}{PARAGRAPH_JOIN}{unit}" if current else unit
        if len(joined) <= limit:
            current = joined
            continue
        if current:
            windows.append(current)
            overlap = _overlap_tail(current)
            # Overlap only when it still leaves room for the unit that starts the next window.
            current = (
                f"{overlap} {unit}" if len(overlap) + 1 + len(unit) <= limit else unit
            )
        else:
            current = unit
    if current:
        windows.append(current)
    return windows


def _with_heading(heading: str | None, body: str) -> str:
    """Put the heading on its own line above the body, so each chunk keeps its context."""
    return f"{heading}\n{body}" if heading else body


def _location(section: _Section) -> str | None:
    """The label shown with a chunk: heading and page when both are known, capped in length."""
    parts = [part for part in (section.heading, section.location) if part]
    unique = list(dict.fromkeys(parts))
    if not unique:
        return None
    return " - ".join(unique)[:MAX_LOCATION_CHARS]


def chunk_blocks(blocks: list[Block]) -> list[ChunkDraft]:
    """Split paragraphs into chunks (see the module docstring for the sizes).

    Args:
        blocks: paragraphs in reading order, each with its heading and location.

    Returns:
        Chunks in reading order; every chunk is at most HARD_MAX_CHARS long, and empty input
        gives an empty list.
    """
    whole: list[ChunkDraft] = []  # whole sections, still eligible to merge with a neighbour
    result: list[ChunkDraft] = []

    def flush_whole() -> None:
        """Move the pending merged chunk, if any, to the result."""
        if whole:
            result.append(whole.pop())

    for section in _group_sections(blocks):
        heading_cost = len(section.heading) + 1 if section.heading else 0
        body = PARAGRAPH_JOIN.join(section.paragraphs)
        location = _location(section)
        if len(body) + heading_cost > HARD_MAX_CHARS or (
            len(body) + heading_cost > TARGET_MAX_CHARS and len(section.paragraphs) > 1
        ):
            # Long section: it stands alone, cut into windows.
            flush_whole()
            windows = _split_body(section.paragraphs, HARD_MAX_CHARS - heading_cost)
            result.extend(ChunkDraft(_with_heading(section.heading, w), location) for w in windows)
            continue
        chunk = ChunkDraft(_with_heading(section.heading, body), location)
        if whole and len(whole[-1].text) < TARGET_MIN_CHARS:
            pending = whole.pop()
            merged_length = len(pending.text) + len(PARAGRAPH_JOIN) + len(chunk.text)
            if merged_length <= HARD_MAX_CHARS:
                whole.append(
                    ChunkDraft(f"{pending.text}{PARAGRAPH_JOIN}{chunk.text}", pending.location)
                )
                continue
            result.append(pending)
        else:
            flush_whole()
        whole.append(chunk)
    flush_whole()
    return result
