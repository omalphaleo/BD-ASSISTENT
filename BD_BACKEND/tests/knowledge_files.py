"""Builders for synthetic knowledge documents: PDF, DOCX, TXT and MD bytes (a test helper).

Needed so the knowledge tests create their input files in memory instead of committing binary
fixtures: every document is built from invented company text ("Acme Test Co"), so it is easy to
read and change. Used by test_kb_extract_chunk_filters.py, test_kb_sources_api.py and
test_kb_pipeline.py. The text PDF is written by hand (one Helvetica text object per page), which
is enough for pypdf to read it back; the scanned PDF is a page with no text at all.
"""

import io

from docx import Document
from pypdf import PdfWriter

# One proof-worthy paragraph (a figure, a client, a result) used across the tests.
PROOF_PARAGRAPH = (
    "Acme Test Co migrated the Orion Retail team from spreadsheets to Salesforce in 12 weeks. "
    "The project cut manual reporting time by 40% for 1,200 users and won the 2023 Partner Award."
)


def _pdf_escape(text: str) -> str:
    """Escape the characters that are special inside a PDF string."""
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def text_pdf(pages: list[str]) -> bytes:
    """A PDF with one page per string, each line of the string on its own text line."""
    page_count = len(pages)
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(page_count))
    objects: dict[int, str] = {
        1: "<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>",
        3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for index, page_text in enumerate(pages):
        page_number, content_number = 4 + 2 * index, 5 + 2 * index
        lines = " ".join(f"({_pdf_escape(line)}) Tj T*" for line in page_text.split("\n"))
        stream = f"BT /F1 11 Tf 14 TL 40 750 Td {lines} ET"
        objects[page_number] = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content_number} 0 R /Resources << /Font << /F1 3 0 R >> >> >>"
        )
        objects[content_number] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
    body = "%PDF-1.4\n"
    offsets: list[int] = []
    for number in sorted(objects):
        offsets.append(len(body.encode("latin-1")))
        body += f"{number} 0 obj\n{objects[number]}\nendobj\n"
    xref_at = len(body.encode("latin-1"))
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    body += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    body += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    return body.encode("latin-1")


def scanned_pdf() -> bytes:
    """A PDF whose only page has no text layer, like a scan."""
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def encrypted_pdf() -> bytes:
    """A password-protected PDF."""
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    writer.encrypt("secret")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx_bytes(
    *, heading: str = "Case studies", paragraphs: list[str] | None = None, table: bool = True
) -> bytes:
    """A DOCX with one Heading 1, some paragraphs and (optionally) a two-column facts table."""
    document = Document()
    document.add_heading(heading, level=1)
    for paragraph in paragraphs if paragraphs is not None else [PROOF_PARAGRAPH]:
        document.add_paragraph(paragraph)
    if table:
        grid = document.add_table(rows=2, cols=2)
        grid.cell(0, 0).text = "Clients"
        grid.cell(0, 1).text = "35"
        grid.cell(1, 0).text = "Certification"
        grid.cell(1, 1).text = "ISO 27001"
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def markdown_bytes(sections: dict[str, str]) -> bytes:
    """A Markdown file with one `# heading` per section."""
    return "\n\n".join(f"# {name}\n\n{body}" for name, body in sections.items()).encode()
