"""Content rules for files attached to a campaign's first email (T-218).

Needed because an attachment is sent to leads, so only a small allowlist of document and image
types may pass: PDF, DOCX, XLSX, PPTX, PNG and JPG. Everything else, and anything that can run code
or hide a link (macros, embedded objects, PDF JavaScript, external links), is refused before the
file is stored. The upload service (campaigns.attachments) calls validate_attachment(); this file
holds only pure checks with no database or storage access.

No malware scanner exists yet (T-218): these checks reduce risk but are NOT a scan. A scanner is
required before real sending is enabled (D-081).
"""

import enum
import io
import re
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass

# Limits (named so tests and the UI text agree): 5 files and 10 MB in total per campaign.
MAX_ATTACHMENTS = 5
MAX_TOTAL_BYTES = 10 * 1024 * 1024
MAX_FILENAME_CHARS = 100
# Archive and PDF scanning bounds, so a crafted file cannot exhaust memory (decompression bomb).
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_RELS_BYTES = 1024 * 1024
MAX_PDF_STREAMS = 5000
MAX_PDF_STREAM_BYTES = 5 * 1024 * 1024
ENCRYPTED_FLAG_BIT = 0x1

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"


class AttachmentRejectionKind(enum.StrEnum):
    """Why a file was refused; the API maps each kind to one fixed message."""

    UNSUPPORTED_TYPE = "unsupported_type"
    MALFORMED = "malformed"
    UNSAFE_CONTENT = "unsafe_content"
    CONTAINS_LINK = "contains_link"
    TOO_LARGE = "too_large"
    TOO_MANY = "too_many"


class AttachmentRejectedError(Exception):
    """The file may not be attached; `kind` says why and `message` is safe to show."""

    def __init__(self, kind: AttachmentRejectionKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True, slots=True)
class FileKind:
    """One allowed file type: its extension, content type and the member an Office file needs."""

    extension: str
    content_type: str
    required_member: str | None = None  # set for the three Office (ZIP) types


ALLOWED_KINDS: dict[str, FileKind] = {
    kind.extension: kind
    for kind in (
        FileKind("pdf", "application/pdf"),
        FileKind(
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "word/document.xml",
        ),
        FileKind(
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "xl/workbook.xml",
        ),
        FileKind(
            "pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "ppt/presentation.xml",
        ),
        FileKind("png", "image/png"),
        FileKind("jpg", "image/jpeg"),
    )
}
# "jpeg" is the same format as "jpg" and is stored as ".jpg".
EXTENSION_ALIASES = {"jpeg": "jpg"}

# Office parts that carry code or foreign objects: macros, ActiveX controls, embedded objects.
_UNSAFE_OFFICE_PARTS = ("vbaproject", "activex", "/embeddings/", "oleobject")
_EXTERNAL_RELATIONSHIP = re.compile(rb'TargetMode\s*=\s*"External"', re.IGNORECASE)
_MACRO_CONTENT_TYPE = re.compile(rb"macroEnabled|vbaProject", re.IGNORECASE)

# PDF names that mean code, hidden files or external content. `#xx` escapes are decoded first.
_PDF_UNSAFE_NAMES = (
    b"/JavaScript",
    b"/JS",
    b"/EmbeddedFile",
    b"/EmbeddedFiles",
    b"/Launch",
    b"/RichMedia",
    b"/Encrypt",
)
_PDF_NAME_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")
_PDF_URI = re.compile(rb"/URI\b|/S\s*/URI|mailto:", re.IGNORECASE)
_PDF_STREAM = re.compile(rb"stream\r?\n(.*?)endstream", re.DOTALL)

MESSAGES = {
    "type": "Only PDF, DOCX, XLSX, PPTX, PNG and JPG files can be attached.",
    "malformed": "The file is damaged, password-protected or not what its name says.",
    "office": "The file contains macros, embedded objects or ActiveX controls.",
    "office_link": "The file contains an external link, which is not allowed in emails.",
    "pdf": "The PDF contains JavaScript, an embedded file, or is encrypted.",
    "pdf_link": "The PDF contains a link, which is not allowed in emails.",
}


def _reject(kind: AttachmentRejectionKind, key: str) -> AttachmentRejectedError:
    """Build the rejection for one message key."""
    return AttachmentRejectedError(kind, MESSAGES[key])


def sanitise_filename(raw_name: str, extension: str) -> str:
    """Return a safe display name: no path, no control or odd characters, one real extension.

    The name the recipient sees is built only from letters, digits, space, dash and underscore
    plus the validated extension, so "..\\evil.exe.pdf" becomes "evil_exe.pdf". Dots inside the
    base name are replaced so a double extension cannot hide a second type.

    Args:
        raw_name: The name the browser sent.
        extension: The validated extension without the dot ("pdf", "jpg", ...).
    """
    base = raw_name.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    stem = base.rsplit(".", maxsplit=1)[0] if "." in base else base
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    stem = re.sub(r"[^A-Za-z0-9 _-]+", "_", stem).strip(" _-")
    stem = re.sub(r"[ _]{2,}", "_", stem)[: MAX_FILENAME_CHARS - len(extension) - 1]
    return f"{stem or 'attachment'}.{extension}"


def detect_extension(raw_name: str) -> str:
    """The allowed extension of a file name.

    Raises:
        AttachmentRejectedError: UNSUPPORTED_TYPE when the extension is missing or not allowed.
    """
    base = raw_name.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    extension = base.rsplit(".", maxsplit=1)[-1].lower() if "." in base else ""
    extension = EXTENSION_ALIASES.get(extension, extension)
    if extension not in ALLOWED_KINDS:
        raise _reject(AttachmentRejectionKind.UNSUPPORTED_TYPE, "type")
    return extension


def _check_office(content: bytes, kind: FileKind) -> None:
    """Reject an Office (ZIP) file with macros, embedded objects, external links or bad shape."""
    if not content.startswith(ZIP_MAGIC):
        raise _reject(AttachmentRejectionKind.MALFORMED, "malformed")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ZIP_ENTRIES or (
                sum(member.file_size for member in members) > MAX_ZIP_UNCOMPRESSED_BYTES
            ):
                raise _reject(AttachmentRejectionKind.UNSAFE_CONTENT, "malformed")
            names = {member.filename for member in members}
            if kind.required_member not in names or any(
                member.flag_bits & ENCRYPTED_FLAG_BIT for member in members
            ):
                raise _reject(AttachmentRejectionKind.MALFORMED, "malformed")
            for member in members:
                lowered = f"/{member.filename.lower()}"
                if any(part in lowered for part in _UNSAFE_OFFICE_PARTS):
                    raise _reject(AttachmentRejectionKind.UNSAFE_CONTENT, "office")
            _check_office_parts(archive, members)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, RuntimeError) as error:
        raise _reject(AttachmentRejectionKind.MALFORMED, "malformed") from error


def _check_office_parts(archive: zipfile.ZipFile, members: list[zipfile.ZipInfo]) -> None:
    """Look inside the small XML parts for macro content types and external relationships."""
    for member in members:
        name = member.filename
        if name == "[Content_Types].xml" and member.file_size <= MAX_RELS_BYTES:
            if _MACRO_CONTENT_TYPE.search(archive.read(member)):
                raise _reject(AttachmentRejectionKind.UNSAFE_CONTENT, "office")
        elif name.endswith(".rels") and member.file_size <= MAX_RELS_BYTES:
            if _EXTERNAL_RELATIONSHIP.search(archive.read(member)):
                raise _reject(AttachmentRejectionKind.CONTAINS_LINK, "office_link")


def _pdf_texts(content: bytes) -> list[bytes]:
    """The raw PDF plus every inflatable stream, with `#xx` name escapes decoded.

    Real PDFs compress their objects, so scanning only the raw bytes would miss a JavaScript
    action inside a stream. Each stream is inflated up to a size cap; undecodable ones (images,
    other filters) are skipped.

    Raises:
        AttachmentRejectedError: UNSAFE_CONTENT when the file has more streams than the cap.
    """
    texts = [content]
    streams = _PDF_STREAM.findall(content)
    if len(streams) > MAX_PDF_STREAMS:
        raise _reject(AttachmentRejectionKind.UNSAFE_CONTENT, "pdf")
    for stream in streams:
        try:
            inflater = zlib.decompressobj()
            texts.append(inflater.decompress(stream, MAX_PDF_STREAM_BYTES))
        except zlib.error:
            continue
    return [
        _PDF_NAME_ESCAPE.sub(lambda match: bytes([int(match.group(1), 16)]), text)
        for text in texts
    ]


def _check_pdf(content: bytes) -> None:
    """Reject a PDF with JavaScript, embedded files, encryption or a link."""
    if not content.startswith(PDF_MAGIC):
        raise _reject(AttachmentRejectionKind.MALFORMED, "malformed")
    for text in _pdf_texts(content):
        if any(name in text for name in _PDF_UNSAFE_NAMES):
            raise _reject(AttachmentRejectionKind.UNSAFE_CONTENT, "pdf")
        if _PDF_URI.search(text):
            raise _reject(AttachmentRejectionKind.CONTAINS_LINK, "pdf_link")


def validate_content(content: bytes, extension: str) -> FileKind:
    """Check the bytes against the type the extension claims.

    Args:
        content: The whole file.
        extension: An allowed extension from `detect_extension`.

    Returns:
        The matching `FileKind` (its content type is what gets stored and sent).

    Raises:
        AttachmentRejectedError: The bytes are not that type or contain unsafe parts.
    """
    kind = ALLOWED_KINDS[extension]
    if extension == "pdf":
        _check_pdf(content)
    elif kind.required_member is not None:
        _check_office(content, kind)
    elif extension == "png" and not content.startswith(PNG_MAGIC):
        raise _reject(AttachmentRejectionKind.MALFORMED, "malformed")
    elif extension == "jpg" and not content.startswith(JPEG_MAGIC):
        raise _reject(AttachmentRejectionKind.MALFORMED, "malformed")
    return kind
