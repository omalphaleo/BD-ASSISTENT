"""Readable notes about caps that a knowledge source hit (T-607, T-611).

Needed so the document pipeline and the website stage can both say "stopped at the limit of ..."
on the source instead of failing silently, through one small shared collector. The notes are
joined onto `knowledge_sources.note` when processing ends. Fixed wording and counts only, never
document or page text.
"""

from dataclasses import dataclass, field


@dataclass(slots=True)
class Notes:
    """Notes collected while a source is processed, joined onto the source at the end."""

    lines: list[str] = field(default_factory=list)

    def add(self, line: str) -> None:
        """Remember one note."""
        self.lines.append(line)

    def text(self) -> str | None:
        """All notes as one text, or None when there are none."""
        return " ".join(self.lines) if self.lines else None
