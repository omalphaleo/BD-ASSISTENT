"""Deterministic filters for knowledge chunks and proof-point candidates (T-607).

Needed because the AI is never trusted on its own: a rule-based pre-filter decides which chunks
are worth an AI call at all (numbers, results, clients, certifications, awards; not boilerplate),
a check proves every number, percentage and capitalised name in a candidate appears in the chunk
it came from (so an invented fact is rejected as "not in source"), and a hash plus a word-overlap
measure drops duplicates and near-duplicates with no embeddings. Pure functions: no database, no
AI, no clock.
"""

import hashlib
import re
from collections.abc import Iterable

# --- Pre-filter -----------------------------------------------------------------------------

_NUMBER = re.compile(r"\d")
# A percentage, a money amount, or a multiplier ("3x", "2.5M", "40k") is a result by itself.
_STRONG_FIGURE = re.compile(
    r"\d\s?%|\bpercent\b|[$€£]\s?\d|\d\s?(?:million|billion|m|k|x)\b", re.IGNORECASE
)
# Words that say a number is about an outcome, a client or a credential.
_RESULT_WORDS = re.compile(
    r"\b(?:reduc\w*|increas\w*|improv\w*|sav(?:ed|ing|ings)|grew|growth|boost\w*|cut|"
    r"deliver\w*|launch\w*|migrat\w*|implement\w*|built|completed|achiev\w*|clients?|"
    r"customers?|projects?|users?|years?|team)\b",
    re.IGNORECASE,
)
# Credentials and recognition count even without a number.
_STRONG_WORDS = re.compile(
    r"\b(?:certified|certification|iso\s?\d+|soc\s?2|award\w*|case study|trusted by|"
    r"clients include|partner of|recognized|recognised|accredited)\b",
    re.IGNORECASE,
)
# Navigation, legal and sign-up text that is never a proof point.
_BOILERPLATE = re.compile(
    r"\b(?:cookie|privacy policy|terms (?:and|&) conditions|terms of (?:use|service)|"
    r"all rights reserved|copyright|subscribe to (?:our )?newsletter|click here|lorem ipsum|"
    r"sign up|log ?in|contact us|read more)\b",
    re.IGNORECASE,
)


# A chunk with this many boilerplate phrases or more is a banner or footer, whatever else it holds.
BOILERPLATE_LIMIT = 3


def looks_proof_worthy(text: str, *, min_chars: int) -> bool:
    """Rule-based pre-filter: does this chunk look like it could hold a proof point?

    A chunk passes when it is at least `min_chars` long and has a signal: a strong figure (a
    percentage, an amount, a multiplier), a number together with a result, client or similar
    word, or a credential word (certified, award, ISO 27001, case study). A chunk that is mostly
    boilerplate (BOILERPLATE_LIMIT or more cookie, legal or sign-up phrases) is dropped even with
    a signal, but one stray phrase next to a real result does not cost the chunk, because short
    sections are merged into one chunk. This only decides whether an AI call is worth making; it
    does not decide what is true.
    """
    if len(text.strip()) < min_chars:
        return False
    has_signal = bool(
        _STRONG_WORDS.search(text)
        or _STRONG_FIGURE.search(text)
        or (_NUMBER.search(text) and _RESULT_WORDS.search(text))
    )
    return has_signal and len(_BOILERPLATE.findall(text)) < BOILERPLATE_LIMIT


# --- Order of analysis ----------------------------------------------------------------------

# Page addresses that usually hold results (T-623).
_PROOF_URL_HINTS = ("case-stud", "customer", "success", "client")
_OUTCOME_WORDS = re.compile(
    r"\b(?:reduced|increased|saved|improved|delivered)\b", re.IGNORECASE
)


def chunk_priority(text: str, page_url: str | None) -> int:
    """How early a chunk should be analysed: higher first (T-623).

    A chunk from a case-study, customer, success or client page scores 4; figures (a number,
    a percentage) 2 and outcome words (reduced, increased, saved, improved, delivered) 1. The
    pipeline sorts by this so a capped run spends its AI calls on the likeliest proof points.
    """
    score = 0
    if page_url and any(hint in page_url.lower() for hint in _PROOF_URL_HINTS):
        score += 4
    if _NUMBER.search(text) or _STRONG_FIGURE.search(text):
        score += 2
    if _OUTCOME_WORDS.search(text):
        score += 1
    return score


# --- Supported-by-source check --------------------------------------------------------------

_NUMBER_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")
_CAPITALISED_WORD = re.compile(r"\b[A-Z][A-Za-z0-9&'-]*")
_SENTENCE_START = re.compile(r"(?:^|(?<=[.!?])\s+)([A-Z][A-Za-z0-9&'-]*)")
_WORD = re.compile(r"[A-Za-z0-9]+")
# Characters of a sentence-opening word that must appear in the source (a stem), because verbs
# change form ("Reduced" in the proof point, "reduction" in the source). Opening words this short
# ("A", "We", "The") are function words and always pass.
SENTENCE_START_STEM_CHARS = 4
SHORT_OPENING_WORD_CHARS = 3


def _normal_numbers(text: str) -> set[str]:
    """Every number in `text` without thousands separators or a trailing dot: "1,200" -> "1200"."""
    return {token.replace(",", "").rstrip(".") for token in _NUMBER_TOKEN.findall(text)}


def _strip_possessive(word: str) -> str:
    """Drop a trailing 's or ' from a word ("Acme's" -> "Acme")."""
    for suffix in ("'s", "’s", "'"):
        if word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def unsupported_details(candidate: str, source: str) -> list[str]:
    """Return the numbers and names in `candidate` that do not appear in `source`.

    Checks, all case-insensitive on names:
    - every number (thousands separators ignored) must occur as a number in the source;
    - a percent sign or the word "percent" in the candidate needs one of them in the source;
    - every capitalised word (names, products, acronyms) must occur as a whole word in the
      source. The first word of a sentence is only compared by its first few letters, because
      it is capitalised by grammar and may be a verb in another form ("Reduced"/"reduction").

    The result lists what was missing (for logs and tests); an empty list means supported. It is
    never shown with the text it came from.
    """
    missing: list[str] = []
    source_numbers = _normal_numbers(source)
    for number in sorted(_normal_numbers(candidate)):
        if number not in source_numbers:
            missing.append(number)
    lowered_source = source.lower()
    if re.search(r"%|\bpercent\b", candidate, re.IGNORECASE) and not re.search(
        r"%|\bpercent\b", lowered_source
    ):
        missing.append("%")
    source_words = {word.lower() for word in _WORD.findall(source)}
    sentence_starts = {match.group(1) for match in _SENTENCE_START.finditer(candidate)}
    for raw in _CAPITALISED_WORD.findall(candidate):
        word = _strip_possessive(raw)
        lowered = word.lower()
        if raw in sentence_starts:
            stem = lowered[:SENTENCE_START_STEM_CHARS]
            found = len(lowered) <= SHORT_OPENING_WORD_CHARS or stem in lowered_source
        else:
            found = all(part.lower() in source_words for part in _WORD.findall(word))
        if not found:
            missing.append(word)
    return missing


# --- Duplicates -----------------------------------------------------------------------------


def normalise_for_hash(text: str) -> str:
    """Lower-case the text and keep only letters and digits, single-spaced."""
    return " ".join(_WORD.findall(text.lower()))


def candidate_hash(text: str) -> str:
    """SHA-256 of the normalised text; case and punctuation do not change it.

    This is the key of the rejection memory.
    """
    return hashlib.sha256(normalise_for_hash(text).encode()).hexdigest()


def token_set(text: str) -> frozenset[str]:
    """The set of normalised words of a text (computed once when many comparisons follow)."""
    return frozenset(normalise_for_hash(text).split())


def jaccard(first: frozenset[str], second: frozenset[str]) -> float:
    """Word-overlap (Jaccard) of two word sets from 0 to 1; 1 means the same set of words."""
    if not first or not second:
        return 0.0
    return len(first & second) / len(first | second)


def similarity(first: str, second: str) -> float:
    """Word-overlap (Jaccard) of two texts from 0 to 1."""
    return jaccard(token_set(first), token_set(second))


def is_near_duplicate(
    tokens: frozenset[str], others: Iterable[frozenset[str]], *, threshold: float
) -> bool:
    """True when the word set `tokens` is at least `threshold` similar to any set in `others`."""
    return any(jaccard(tokens, other) >= threshold for other in others)
