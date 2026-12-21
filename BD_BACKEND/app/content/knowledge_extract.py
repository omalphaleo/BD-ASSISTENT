"""Read text out of an uploaded PDF, DOCX, TXT or MD file, or a pasted text (T-607).

Needed because the knowledge pipeline starts from plain text: the upload service calls
extract_blocks() to refuse a bad file before anything is stored, and the pipeline job calls it
again to turn the stored bytes into headed paragraphs for the chunker. Pure
functions, no database or storage. The file is untrusted: sizes, entries and pages are bounded,
encrypted or damaged files are refused with a readable message, and control characters are
stripped from everything that comes out. Scanned PDFs (no text layer) are refused because OCR is
not supported. Unlike campaign attachments, links inside a document are allowed: the text is
only read, never sent on as a file.
"""

import io
import re
import zipfile
from dataclasses import dataclass
from enum import StrEnum

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PyPdfError

# Extensions a knowledge document may have (the upload also checks the bytes, not just the name).
DOCUMENT_EXTENSIONS = ("pdf", "docx", "txt", "md")
PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"
# Decompression-bomb bounds for DOCX (a ZIP) and a page bound for PDF.
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_PDF_PAGES = 500
DOCX_REQUIRED_MEMBER = "word/document.xml"
ENCRYPTED_FLAG_BIT = 0x1
DOCX_HEADING_PREFIX = "Heading"

# Everything below a space except tab and newline, plus DEL: it breaks PostgreSQL text (NUL) and
# can hide instructions in what the AI reads.
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_MARKDOWN_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_BLANK_LINES = re.compile(r"\n\s*\n")

MESSAGES = {
    "type": "Only PDF, DOCX, TXT and MD documents can be added.",
    "malformed": "The file is damaged, password-protected or not what its name says.",
    "no_text": "no text layer, OCR not supported",
    "empty": "The document has no readable text.",
    "too_many_pages": "The PDF has too many pages.",
}


class DocumentRejectionKind(StrEnum):
    """Why a document was refused; the API maps each kind to one HTTP status."""

    UNSUPPORTED_TYPE = "unsupported_type"
    MALFORMED = "malformed"
    NO_TEXT_LAYER = "no_text_layer"
    EMPTY = "empty"


class DocumentRejectedError(Exception):
    """The document cannot be read; `kind` says why and `message` is safe to show."""

    def __init__(self, kind: DocumentRejectionKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True, slots=True)
class Block:
    """One paragraph of source text with the heading it sits under and where it was found."""

    text: str
    heading: str | None = None
    location: str | None = None


def clean_text(text: str) -> str:
    """Remove control characters (keeping tabs and newlines) and normalise line endings."""
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL_CHARACTERS.sub("", unified)


def detect_extension(file_name: str) -> str:
    """The allowed extension of a file name, lower case, without the dot.

    Raises:
        DocumentRejectedError: UNSUPPORTED_TYPE when it is missing or not allowed.
    """
    base = file_name.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    extension = base.rsplit(".", maxsplit=1)[-1].lower() if "." in base else ""
    if extension not in DOCUMENT_EXTENSIONS:
        raise DocumentRejectedError(DocumentRejectionKind.UNSUPPORTED_TYPE, MESSAGES["type"])
    return extension


def _malformed() -> DocumentRejectedError:
    """The error for a file that is damaged, encrypted or not its claimed type."""
    return DocumentRejectedError(DocumentRejectionKind.MALFORMED, MESSAGES["malformed"])


def _text_blocks(text: str) -> list[Block]:
    """Split plain or Markdown text into paragraphs; `#` headings become heading context."""
    blocks: list[Block] = []
    heading: str | None = None
    for paragraph in _BLANK_LINES.split(clean_text(text)):
        lines = paragraph.strip("\n").split("\n")
        body: list[str] = []
        for line in lines:
            match = _MARKDOWN_HEADING.match(line)
            if match:
                if body:
                    blocks.append(Block("\n".join(body).strip(), heading, heading))
                    body = []
                heading = match.group(2).strip()
            else:
                body.append(line)
        joined = "\n".join(body).strip()
        if joined:
            blocks.append(Block(joined, heading, heading))
    return blocks


def _decode_text(content: bytes) -> str:
    """Decode a text file: UTF-8 (with or without BOM), then Windows-1252 as a fallback.

    Raises:
        DocumentRejectedError: MALFORMED when the bytes contain NUL (a binary file renamed .txt).
    """
    if b"\x00" in content:
        raise _malformed()
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def _check_docx_archive(content: bytes) -> None:
    """Refuse a DOCX that is not a ZIP with a document part, is encrypted or looks like a bomb.

    Raises:
        DocumentRejectedError: MALFORMED in each of those cases.
    """
    if not content.startswith(ZIP_MAGIC):
        raise _malformed()
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            total = sum(member.file_size for member in members)
            if len(members) > MAX_ZIP_ENTRIES or total > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise _malformed()
            names = {member.filename for member in members}
            if DOCX_REQUIRED_MEMBER not in names or any(
                member.flag_bits & ENCRYPTED_FLAG_BIT for member in members
            ):
                raise _malformed()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, RuntimeError) as error:
        raise _malformed() from error


def _table_rows(table: Table) -> list[str]:
    """One line per table row, cells joined by " | ", so a facts table stays readable."""
    lines: list[str] = []
    for row in table.rows:
        cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
        if cells:
            lines.append(" | ".join(cells))
    return lines


def _docx_blocks(content: bytes) -> list[Block]:
    """Paragraphs and tables of a DOCX in order; paragraphs styled Heading N set the heading."""
    _check_docx_archive(content)
    try:
        document = Document(io.BytesIO(content))
        blocks: list[Block] = []
        heading: str | None = None
        for child in document.element.body.iterchildren():
            tag = child.tag.rsplit("}", maxsplit=1)[-1]
            if tag == "p":
                paragraph = Paragraph(child, document)  # type: ignore[arg-type]
                text = clean_text(paragraph.text).strip()
                style = paragraph.style.name if paragraph.style is not None else ""
                if not text:
                    continue
                if style and style.startswith(DOCX_HEADING_PREFIX):
                    heading = text
                else:
                    blocks.append(Block(text, heading, heading))
            elif tag == "tbl":
                table = Table(child, document)  # type: ignore[arg-type]
                text = clean_text("\n".join(_table_rows(table))).strip()
                if text:
                    blocks.append(Block(text, heading, heading))
        return blocks
    except DocumentRejectedError:
        raise
    except Exception as error:  # python-docx raises many different types on a damaged file
        raise _malformed() from error


def _pdf_blocks(content: bytes) -> list[Block]:
    """Text of each PDF page as paragraphs located "page N".

    Raises:
        DocumentRejectedError: MALFORMED for a damaged or encrypted PDF or one with too many
            pages; NO_TEXT_LAYER when no page has any text (a scan: OCR is not supported).
    """
    if not content.startswith(PDF_MAGIC):
        raise _malformed()
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise _malformed()
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentRejectedError(
                DocumentRejectionKind.MALFORMED, MESSAGES["too_many_pages"]
            )
        blocks: list[Block] = []
        for number, page in enumerate(reader.pages, start=1):
            text = clean_text(page.extract_text() or "")
            for paragraph in _BLANK_LINES.split(text):
                if paragraph.strip():
                    blocks.append(Block(paragraph.strip(), None, f"page {number}"))
    except DocumentRejectedError:
        raise
    except (PyPdfError, ValueError, OSError, RuntimeError, KeyError, TypeError) as error:
        raise _malformed() from error
    if not blocks:
        raise DocumentRejectedError(DocumentRejectionKind.NO_TEXT_LAYER, MESSAGES["no_text"])
    return blocks


def extract_blocks(content: bytes, extension: str) -> list[Block]:
    """Turn the bytes of a document into paragraphs with their heading and location.

    Args:
        content: The whole file.
        extension: One of DOCUMENT_EXTENSIONS (from detect_extension).

    Returns:
        At least one block.

    Raises:
        DocumentRejectedError: the file is damaged, encrypted, a scan without text, or empty.
    """
    if extension == "pdf":
        blocks = _pdf_blocks(content)
    elif extension == "docx":
        blocks = _docx_blocks(content)
    elif extension in ("txt", "md"):
        blocks = _text_blocks(_decode_text(content))
    else:
        raise DocumentRejectedError(DocumentRejectionKind.UNSUPPORTED_TYPE, MESSAGES["type"])
    if not blocks:
        raise DocumentRejectedError(DocumentRejectionKind.EMPTY, MESSAGES["empty"])
    return blocks


def text_to_blocks(text: str) -> list[Block]:
    """Paragraphs of pasted text (Markdown headings are honoured).

    Raises:
        DocumentRejectedError: EMPTY when nothing readable is left after cleaning.
    """
    blocks = _text_blocks(text)
    if not blocks:
        raise DocumentRejectedError(DocumentRejectionKind.EMPTY, MESSAGES["empty"])
    return blocks
