"""Tests for reading documents, chunking, the pre-filter and the supported-by-source check (T-607).

Needed because the knowledge pipeline is only as safe as its deterministic parts: every format
must yield text, a scanned or damaged file must be refused with a readable message, chunks must
keep their size limits and overlap, the pre-filter must pick proof-worthy chunks and drop
boilerplate, and the number-and-name check must reject an invented fact. All input is built in
memory from invented text; no database and no AI.
"""

from collections.abc import Callable

import pytest
from knowledge_files import (
    PROOF_PARAGRAPH,
    docx_bytes,
    encrypted_pdf,
    markdown_bytes,
    scanned_pdf,
    text_pdf,
)

from app.content.knowledge_chunking import (
    HARD_MAX_CHARS,
    OVERLAP_CHARS,
    TARGET_MIN_CHARS,
    chunk_blocks,
)
from app.content.knowledge_extract import (
    Block,
    DocumentRejectedError,
    DocumentRejectionKind,
    clean_text,
    detect_extension,
    extract_blocks,
    text_to_blocks,
)
from app.content.knowledge_filters import (
    candidate_hash,
    is_near_duplicate,
    looks_proof_worthy,
    similarity,
    token_set,
    unsupported_details,
)

SOURCE = (
    "Acme Test Co reduced onboarding time by 40% for 1,200 users in 2023. "
    "The company is ISO 27001 certified and works with Orion Retail."
)


def _joined(blocks: list[Block]) -> str:
    """All block text in one string, for "does this text come out" checks."""
    return "\n".join(block.text for block in blocks)


# --- Extraction per format --------------------------------------------------------------


def test_txt_is_read_as_utf8() -> None:
    """A UTF-8 text file (with a BOM) comes out as paragraphs."""
    blocks = extract_blocks("\ufeffFirst paragraph.\n\nSecond one, café.".encode(), "txt")

    assert [block.text for block in blocks] == ["First paragraph.", "Second one, café."]


def test_txt_falls_back_to_windows_1252() -> None:
    """A file that is not valid UTF-8 is read as Windows-1252 instead of failing."""
    blocks = extract_blocks("Café résumé".encode("cp1252"), "txt")

    assert "Café résumé" in _joined(blocks)


def test_markdown_headings_become_context() -> None:
    """Each paragraph carries the nearest `#` heading as its heading and location."""
    blocks = extract_blocks(
        markdown_bytes({"Results": "We cut costs by 30%.", "Awards": "We won the 2023 award."}),
        "md",
    )

    assert [(block.heading, block.text) for block in blocks] == [
        ("Results", "We cut costs by 30%."),
        ("Awards", "We won the 2023 award."),
    ]


def test_docx_headings_paragraphs_and_tables_are_read() -> None:
    """A DOCX gives its Heading 1 as context, its paragraphs, and table rows joined by " | "."""
    blocks = extract_blocks(docx_bytes(), "docx")

    text = _joined(blocks)
    assert PROOF_PARAGRAPH in text
    assert "Clients | 35" in text and "Certification | ISO 27001" in text
    assert all(block.heading == "Case studies" for block in blocks)


def test_pdf_text_is_read_with_its_page() -> None:
    """A PDF with a text layer gives its text, located by page number."""
    blocks = extract_blocks(text_pdf(["Page one result: 40% faster.", "Page two award."]), "pdf")

    assert "40% faster" in _joined(blocks)
    assert {block.location for block in blocks} == {"page 1", "page 2"}


def test_scanned_pdf_is_refused_with_the_readable_message() -> None:
    """A PDF without a text layer is refused: "no text layer, OCR not supported"."""
    with pytest.raises(DocumentRejectedError) as caught:
        extract_blocks(scanned_pdf(), "pdf")

    assert caught.value.kind is DocumentRejectionKind.NO_TEXT_LAYER
    assert caught.value.message == "no text layer, OCR not supported"


@pytest.mark.parametrize(
    ("build", "extension"),
    [
        (encrypted_pdf, "pdf"),  # password protected
        (lambda: b"this is not a pdf", "pdf"),  # wrong magic bytes
        (lambda: b"PK\x03\x04 not really a zip", "docx"),  # broken archive
        (lambda: b"plain text renamed", "docx"),  # not a ZIP at all
        (lambda: b"abc\x00def", "txt"),  # a binary file renamed .txt
    ],
)
def test_damaged_or_protected_files_are_malformed(
    build: Callable[[], bytes], extension: str
) -> None:
    """Encrypted, damaged or mislabelled files are refused as malformed, never read.

    The bytes are built inside the test (not at collection time), so a problem building a file
    fails one test instead of stopping the whole module from being collected.
    """
    with pytest.raises(DocumentRejectedError) as caught:
        extract_blocks(build(), extension)

    assert caught.value.kind is DocumentRejectionKind.MALFORMED


def test_empty_text_is_refused() -> None:
    """A file with nothing but whitespace has no readable text."""
    with pytest.raises(DocumentRejectedError) as caught:
        extract_blocks(b"  \n\n \n", "txt")

    assert caught.value.kind is DocumentRejectionKind.EMPTY


@pytest.mark.parametrize("name", ["deck.pptx", "image.png", "notes", "x.exe"])
def test_other_types_are_unsupported(name: str) -> None:
    """Only PDF, DOCX, TXT and MD names are accepted (no images, no slides)."""
    with pytest.raises(DocumentRejectedError) as caught:
        detect_extension(name)

    assert caught.value.kind is DocumentRejectionKind.UNSUPPORTED_TYPE


def test_extension_is_case_insensitive_and_path_safe() -> None:
    """The extension is read from the last path part, in lower case."""
    assert detect_extension("C:\\docs\\Report.PDF") == "pdf"
    assert detect_extension("../../notes.md") == "md"


def test_control_characters_are_stripped_but_text_stays() -> None:
    """NUL and other control characters are removed; tabs and newlines stay."""
    assert clean_text("a\x00b\x07c\td\r\ne") == "abc\td\ne"
    assert text_to_blocks("Hello\x01 world")[0].text == "Hello world"


# --- Chunking ---------------------------------------------------------------------------


def test_short_sections_are_merged_with_their_headings_kept() -> None:
    """Two short sections become one chunk that still shows both headings; location = first."""
    chunks = chunk_blocks(
        [
            Block("We cut costs by 30%.", "Results", "Results"),
            Block("We hold ISO 27001.", "Security", "Security"),
        ]
    )

    assert len(chunks) == 1
    assert "Results\nWe cut costs" in chunks[0].text and "Security\nWe hold ISO" in chunks[0].text
    assert chunks[0].location == "Results"


def test_long_sections_are_cut_with_limit_and_overlap() -> None:
    """A long section is cut into chunks of at most 1,200 characters that overlap."""
    paragraphs = [f"Paragraph {index} " + "word " * 28 for index in range(30)]
    chunks = chunk_blocks([Block(text, "Long", "Long") for text in paragraphs])

    assert len(chunks) > 1
    assert all(len(chunk.text) <= HARD_MAX_CHARS for chunk in chunks)
    assert all(chunk.text.startswith("Long\n") for chunk in chunks)  # heading kept as context
    # The second chunk starts with words the first one ended with.
    opening = chunks[1].text.split("\n", 1)[1][:30]
    assert opening in chunks[0].text
    assert OVERLAP_CHARS < TARGET_MIN_CHARS  # the overlap is a small part of a chunk


def test_a_paragraph_without_sentence_ends_is_cut_on_spaces() -> None:
    """One enormous unpunctuated paragraph still ends up in chunks within the limit."""
    chunks = chunk_blocks([Block("word " * 1000, None, None)])

    assert len(chunks) > 1
    assert all(len(chunk.text) <= HARD_MAX_CHARS for chunk in chunks)


def test_empty_input_gives_no_chunks() -> None:
    """No blocks, no chunks."""
    assert chunk_blocks([]) == []


# --- Pre-filter -------------------------------------------------------------------------


def test_prefilter_keeps_a_chunk_with_results_and_figures() -> None:
    """A chunk with a percentage, a client and an award passes."""
    assert looks_proof_worthy(PROOF_PARAGRAPH, min_chars=150)


def test_prefilter_keeps_a_certification_without_numbers() -> None:
    """Credentials count even when the chunk has no number."""
    text = "Acme Test Co is a certified Salesforce partner, recognized for its delivery. " * 3
    assert looks_proof_worthy(text, min_chars=150)


def test_prefilter_drops_short_chunks() -> None:
    """A chunk under the minimum length is dropped even if it has a figure."""
    assert not looks_proof_worthy("We cut costs by 40%.", min_chars=150)


def test_prefilter_drops_boilerplate() -> None:
    """Cookie and legal text is dropped even when it contains numbers."""
    text = "We use cookies. Read our privacy policy. All rights reserved 2023. " * 4
    assert not looks_proof_worthy(text, min_chars=150)


def test_prefilter_drops_a_banner_even_with_a_figure_but_keeps_a_stray_phrase() -> None:
    """Many boilerplate phrases make a footer; one stray phrase beside a real result does not."""
    footer = "Cookie policy. Privacy policy. All rights reserved. Read more. 40% off. " * 3
    stray = f"{PROOF_PARAGRAPH} Read more on our site."

    assert not looks_proof_worthy(footer, min_chars=150)
    assert looks_proof_worthy(stray, min_chars=150)


def test_prefilter_drops_plain_prose_without_signals() -> None:
    """A long chunk with no figure, client, result or credential does not pass."""
    text = "We are a friendly team that likes to talk about technology and coffee. " * 4
    assert not looks_proof_worthy(text, min_chars=150)


# --- Supported-by-source check ----------------------------------------------------------


def test_a_faithful_candidate_is_supported() -> None:
    """Every number and name is in the source (thousands separator and verb form tolerated)."""
    candidate = "Reduced onboarding time by 40% for 1200 users at Acme Test Co."

    assert unsupported_details(candidate, SOURCE) == []


def test_a_changed_number_is_not_supported() -> None:
    """55 is not in the source: the candidate is rejected."""
    assert "55" in unsupported_details("Acme Test Co cut onboarding time by 55%.", SOURCE)


def test_an_invented_name_is_not_supported() -> None:
    """Globex is not in the source: the candidate is rejected."""
    assert "Globex" in unsupported_details("Acme Test Co works with Globex.", SOURCE)


def test_a_percent_sign_needs_one_in_the_source() -> None:
    """A percentage in the candidate needs a percent sign (or the word) in the source."""
    assert "%" in unsupported_details("It grew 40%.", "Revenue grew 40 last year.")


def test_possessives_and_short_sentence_openers_pass() -> None:
    """"Acme's" matches Acme, and an opener like "The" is a function word."""
    assert unsupported_details("The ISO 27001 badge is Acme's.", SOURCE) == []


# --- Duplicates -------------------------------------------------------------------------


def test_hash_ignores_case_and_punctuation() -> None:
    """The memory key is the same for the same sentence in another case or punctuation."""
    assert candidate_hash("Acme cut costs by 40%!") == candidate_hash("acme  cut costs by 40")
    assert candidate_hash("Acme cut costs") != candidate_hash("Acme cut prices")


def test_near_duplicates_are_found_by_word_overlap() -> None:
    """A reworded sentence is similar; an unrelated one is not."""
    original = "Acme Test Co cut onboarding time by 40 percent for Orion Retail."
    reworded = "Acme Test Co cut the onboarding time by 40 percent for Orion Retail."
    other = "The company holds ISO 27001 certification."

    assert similarity(original, reworded) >= 0.8
    assert is_near_duplicate(token_set(reworded), [token_set(original)], threshold=0.8)
    assert not is_near_duplicate(token_set(other), [token_set(original)], threshold=0.8)
