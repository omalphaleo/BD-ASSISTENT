"""The nine automatic draft checks (M4-A3, D-086, Q-CONTENT-09).

Needed so no AI draft or rep edit reaches approval without being checked by rules that never
vary: required and fixed sections, length, placeholders, name and company, sourced claims,
offerings and banned phrases, links, style and eligibility. The drafting engine (M4-A4) delegates
`validate_email` to run_validators(); W2's draft and review code stores the nine outcomes as
ValidationResult rows and applies the retry and approval rules. Warn-versus-fail follows the
approved M4-A3 plan: hard rules and fabrication guardrails Fail, wording-length and style are
Warnings. The checks are deterministic text rules (no AI call), read only, write nothing and
log nothing, so no lead data can leak through this module.
"""

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.contracts import (
    CheckOutcome,
    CheckStatus,
    DraftedEmail,
    LeadFacts,
    ValidationRequest,
    ValidatorCheck,
)
from app.compliance.eligibility import build_context, check_eligibility
from app.content.defaults import ALLOWED_FIXED_TOKENS
from app.content.models import (
    EmailStructure,
    EmailStructureStep,
    KnowledgeItem,
    KnowledgeItemStatus,
    SectionKind,
    StructureSection,
    VoiceSetting,
)
from app.leads.models import Person

# --- Rules kept in code (M4-A3 plan, decisions 2 to 7) ---

# The four offerings Alphaleo can credibly pitch (D-035); named in the check 6 message.
ALPHALEO_OFFERINGS: tuple[str, ...] = (
    "Salesforce implementation",
    "migration from other CRM platforms",
    "optimization of existing Salesforce setups",
    "custom development, integrations and managed support",
)
# Services Alphaleo does not provide; mentioning one is a Fail (approved list, decision 4).
NOT_OFFERED_TERMS: tuple[str, ...] = (
    "staffing",
    "recruiting",
    "seo",
    "digital marketing",
    "web design",
    "web hosting",
    "hardware",
    "payroll",
    "penetration testing",
)
# Names the AI may use without a source: our own company and the platform we work on.
ALWAYS_ALLOWED_NAMES: tuple[str, ...] = ("alphaleo", "salesforce")
# Subject limit used when the structure's subject section sets none (D-084).
DEFAULT_SUBJECT_MAX_CHARS = 60
# A body may exceed its word limit by this share before it is flagged: with a limit of 100,
# 130 words is accepted and 131 is not. The same share applies to every step (T-325).
WORD_LIMIT_TOLERANCE_PERCENT = 30
SUBJECT_SECTION_NAME = "subject"
# All-caps words of four or more letters are shouting unless they are one of these acronyms;
# two- and three-letter capitals (AI, IT, HR) always pass (approved detail rule 4).
ALLOWED_ACRONYMS: frozenset[str] = frozenset(
    {"CRM", "ERP", "SMB", "API", "CPQ", "SAAS", "B2B", "B2C", "GDPR", "HIPAA", "KPI", "ROI", "SLA"}
)
MAX_EXCLAMATION_MARKS = 1
# A phrase ending in a legal form is certainly a company name: naming another lead's one Fails.
LEGAL_COMPANY_SUFFIXES = (
    "Inc",
    "Ltd",
    "LLC",
    "LLP",
    "Corp",
    "Corporation",
    "GmbH",
    "Limited",
    "Company",
    "Co",
    "Pvt",
)
# These words end company names but are also ordinary business and job-title words ("Enterprise
# Solutions", "Digital Systems"), so a phrase ending in one is only a Warning: the rep sees it
# but a correct email is never blocked by a guess (T-320).
DESCRIPTIVE_COMPANY_SUFFIXES = ("Technologies", "Technology", "Solutions", "Systems", "Group")
COMPANY_SUFFIXES = "|".join((*LEGAL_COMPANY_SUFFIXES, *DESCRIPTIVE_COMPANY_SUFFIXES))
_LEGAL_SUFFIX_SET = frozenset(suffix.casefold() for suffix in LEGAL_COMPANY_SUFFIXES)

# --- Patterns ---

_PLACEHOLDER = re.compile(r"\{[^{}]*\}|\[[^\[\]]*\]")
# A number not glued to a letter, so "B2B" or "3x" is not a claim; keeps %, $ and commas out.
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?!\w)")
_CASE_STUDY = re.compile(r"\bcase stud(?:y|ies)\b", re.IGNORECASE)
_CLIENT_CUE = re.compile(
    r"(?i:worked with|work with|helped|clients? (?:like|such as|including)|"
    r"customers? (?:like|such as|including))\s+"
    r"([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,3})"
)
_COMPANY_PHRASE = re.compile(rf"((?:[A-Z][\w&.'-]*\s+){{1,4}}(?:{COMPANY_SUFFIXES})\b)")
# Honorifics ("Mr.", "Dr") are part of the captured name so "Hi Mr. Nagaraj" is read as one name.
_HONORIFIC = r"(?:Mr|Mrs|Ms|Miss|Dr)\b\.?"
_ADDRESSED_NAME = re.compile(rf"\b(?:Hi|Hello|Dear|Hey)\s+((?:{_HONORIFIC}\s+)?[A-Z][\w'-]*)")
_LEADING_HONORIFIC = re.compile(rf"^\s*{_HONORIFIC}\s*", re.IGNORECASE)
# A meeting length ("15-minute", "15 minutes", "15-20 min") is not a factual claim to source.
_DURATION = re.compile(r"\b\d+(?:\s*[-\u2013]\s*\d+)?[\s-]*(?:minutes?|mins?)\b", re.IGNORECASE)
_GREETING_LINE = re.compile(r"^\s*(?:hi|hello|dear|hey)\s+([^,\n]+?)\s*,", re.IGNORECASE)
_LINK = re.compile(
    r"https?://\S+|\bwww\.\S+|\bmailto:\S+|"
    r"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:com|net|org|io|co|in|ai|tech|dev|app|uk|us|biz|"
    r"info)\b",
    re.IGNORECASE,
)
_ATTACHMENT_WORD = re.compile(r"\b(?:attached|attachments?|enclosed)\b", re.IGNORECASE)
_ALL_CAPS_WORD = re.compile(r"\b[A-Z]{4,}\b")
_TOKEN_ONLY_LINE = re.compile(r"(?:\{[^{}]*\}\s*)+")
_LINE_PART = re.compile(r"(\{[^{}]*\}|\s+)")


class ValidatorSetupError(Exception):
    """The validators cannot run because the content they check against is missing.

    Raised for an unknown email step or an email structure that was never seeded; it signals a
    deployment problem (run `python -m app.content.seed_defaults`), not a bad draft.
    """


@dataclass(frozen=True, slots=True)
class SectionSpec:
    """One section of an email structure, as the checks need it (no database object)."""

    name: str
    kind: SectionKind
    content: str
    max_chars: int | None
    is_optional: bool


@dataclass(frozen=True, slots=True)
class StructureSpec:
    """An email structure's word limits and ordered sections."""

    min_words: int | None
    max_words: int
    sections: tuple[SectionSpec, ...]


def _outcome(
    check: ValidatorCheck, failures: Iterable[str] = (), warnings: Iterable[str] = ()
) -> CheckOutcome:
    """Build one outcome: Fail beats Warning beats Pass; findings become the message."""
    failed = list(dict.fromkeys(failures))
    warned = list(dict.fromkeys(warnings))
    if failed:
        return CheckOutcome(check, CheckStatus.FAILED, "; ".join(failed + warned))
    if warned:
        return CheckOutcome(check, CheckStatus.WARNING, "; ".join(warned))
    return CheckOutcome(check, CheckStatus.PASSED, "")


def _ai_texts(email: DraftedEmail) -> list[str]:
    """The text the AI wrote (subject and AI sections), which checks 3 and 5 to 8 inspect.

    Fixed sections are the admin's own wording, verified by check 1, so they are not scanned.
    """
    return [email.subject, *email.ai_sections.values()]


def _normalize(text: str) -> str:
    """Lower-case text with every run of punctuation and spaces reduced to one space."""
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _clean_name(name: str) -> str:
    """The name without a leading honorific and without edge punctuation or hyphens.

    "Mr. Nagaraj -" becomes "Nagaraj". Falls back to the trimmed original when nothing is left,
    so an odd value never turns into an empty pattern that matches everything.
    """
    stripped = _LEADING_HONORIFIC.sub("", name).strip(" \t.,;:-\u2013\u2014")
    return stripped or name.strip()


def _same_name(first: str, second: str) -> bool:
    """True when two names are equal ignoring case, honorifics and edge punctuation."""
    return _normalize(_clean_name(first)) == _normalize(_clean_name(second))


def _word_pattern(term: str) -> re.Pattern[str]:
    """A case-insensitive pattern matching `term` as a whole word or phrase (also "100%")."""
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


# --- Check 1: required sections, fixed parts ---


def _fixed_line_patterns(content: str) -> list[re.Pattern[str]]:
    """Turn a fixed section into one pattern per required line, tokens matching any text.

    A line made only of tokens (a signature line) is skipped, because the composer drops it
    when the rep has no value for it (for example no phone). Spaces match any whitespace.
    """
    patterns: list[re.Pattern[str]] = []
    for line in content.splitlines():
        if not line.strip() or _TOKEN_ONLY_LINE.fullmatch(line.strip()):
            continue
        regex = ""
        for part in _LINE_PART.split(line.strip()):
            if not part:
                continue
            if part.startswith("{"):
                regex += r"[^\n]+?"
            elif part.isspace():
                regex += r"\s+"
            else:
                regex += re.escape(part)
        # (?<!\w) stops a short fixed line such as "Hi ..." matching inside another word.
        patterns.append(re.compile(rf"(?<!\w){regex}", re.IGNORECASE))
    return patterns


def check_required_sections(email: DraftedEmail, structure: StructureSpec) -> CheckOutcome:
    """Check 1: every required section is present and the fixed wording is unchanged (Fail).

    AI sections must be non-empty unless optional; the subject counts as the "subject" section.
    Fixed wording must appear in the body in structure order, with tokens standing for any text.
    Section keys the structure does not know, or that name a fixed section, are rejected too.
    """
    failures: list[str] = []
    ai_names = {s.name for s in structure.sections if s.kind == SectionKind.AI}
    unknown = sorted(set(email.ai_sections) - ai_names)
    if unknown:
        failures.append(f"Sections not allowed for this email: {', '.join(unknown)}")
    empty: list[str] = []
    changed: list[str] = []
    cursor = 0
    for section in structure.sections:
        if section.kind == SectionKind.AI:
            value = (
                email.subject
                if section.name == SUBJECT_SECTION_NAME
                else email.ai_sections.get(section.name, "")
            )
            if not section.is_optional and not value.strip():
                empty.append(section.name)
            continue
        for pattern in _fixed_line_patterns(section.content):
            match = pattern.search(email.body, cursor)
            if match is None:
                changed.append(section.name)
                break
            cursor = match.end()
    if empty:
        failures.append(f"Empty required sections: {', '.join(empty)}")
    if changed:
        failures.append(f"Fixed text missing or changed: {', '.join(dict.fromkeys(changed))}")
    return _outcome(ValidatorCheck.REQUIRED_SECTIONS, failures)


# --- Check 2:length limits ---


def max_accepted_words(max_words: int) -> int:
    """The most words a body may have before check 2 reports it: the limit plus the tolerance.

    Integer arithmetic (rounded down) so the result never depends on float rounding:
    100 gives 130, 120 gives 156, 70 gives 91 and 50 gives 65.
    """
    return max_words * (100 + WORD_LIMIT_TOLERANCE_PERCENT) // 100


def check_length_limits(email: DraftedEmail, structure: StructureSpec) -> CheckOutcome:
    """Check 2: section character limits Fail (subject 60); word limits only Warn (D-084).

    A body is reported only above its limit plus WORD_LIMIT_TOLERANCE_PERCENT (T-325).

    Words are counted over the whole rendered body, subject excluded (M4-A3 decision 7).
    """
    failures: list[str] = []
    warnings: list[str] = []
    for section in structure.sections:
        if section.kind != SectionKind.AI:
            continue
        limit = section.max_chars
        if section.name == SUBJECT_SECTION_NAME:
            limit = limit or DEFAULT_SUBJECT_MAX_CHARS
            value = email.subject
        else:
            value = email.ai_sections.get(section.name, "")
        if limit is not None and len(value) > limit:
            failures.append(f"{section.name} is {len(value)} characters; the limit is {limit}")
    words = len(email.body.split())
    if structure.min_words is not None and words < structure.min_words:
        warnings.append(f"Body has {words} words; the target is at least {structure.min_words}")
    # A few words over the limit are easy to trim and never worth flagging; only a body clearly
    # beyond the tolerance is reported (T-325). The limit itself stays the admin's value.
    accepted_max = max_accepted_words(structure.max_words)
    if words > accepted_max:
        warnings.append(
            f"Body has {words} words; the limit is {structure.max_words} "
            f"(up to {accepted_max} is accepted)"
        )
    return _outcome(ValidatorCheck.LENGTH_LIMITS, failures, warnings)


# --- Check 3: leftover placeholders ---


def check_no_placeholders(email: DraftedEmail) -> CheckOutcome:
    """Check 3: no {...} or [...] text in AI text, and no unsubstituted token in the body."""
    failures = [
        f"Leftover placeholder: {match.group(0)}"
        for text in _ai_texts(email)
        for match in _PLACEHOLDER.finditer(text)
    ]
    # A fixed-section token the composer failed to fill would reach the prospect as-is.
    failures += [
        f"Unfilled token in body: {token}" for token in ALLOWED_FIXED_TOKENS if token in email.body
    ]
    return _outcome(ValidatorCheck.NO_PLACEHOLDERS, failures)


# --- Check 4: name and company ---


def _company_matches(phrase: str, lead_company: str | None) -> bool:
    """True when a company-looking phrase is the lead's company, Alphaleo or Salesforce."""
    normalized = _normalize(phrase)
    if any(name in normalized for name in ALWAYS_ALLOWED_NAMES):
        return True
    company = _normalize(lead_company or "")
    return bool(company) and (company in normalized or normalized in company)


def _is_lead_role_text(phrase: str, lead: LeadFacts) -> bool:
    """True when the phrase is part of the lead's own job title or department.

    "Senior Director of Enterprise Solutions" holds the company-looking phrase "Enterprise
    Solutions", which describes the person's role and is not another company (T-320).
    """
    words = _normalize(phrase).split()
    roles = (_normalize(lead.job_title or ""), _normalize(lead.department or ""))
    # A sentence start adds a capitalised word ("Your Digital Systems"), so shorter endings of
    # the phrase are tried too, but never a lone suffix word such as "Solutions".
    endings = (" ".join(words[start:]) for start in range(len(words) - 1))
    return any(ending in role for ending in endings for role in roles)


def check_lead_identity(email: DraftedEmail, lead: LeadFacts) -> CheckOutcome:
    """Check 4: this lead's first name and company, and nobody else's (Fail).

    Another company only Fails when it carries a legal form (Inc, Ltd, Corp, ...). A phrase that
    ends in a descriptive word (Solutions, Systems, ...) or appears in the lead's own job title
    is not a certain error, so it is skipped or only Warns (T-320).

    Only what is knowable is checked (M4-A3 decision 2): the greeting names this lead, the first
    name appears, the AI text greets nobody else, and any company-looking phrase is this lead's
    company, Alphaleo or Salesforce. A bare foreign name outside a greeting is not caught.
    """
    failures: list[str] = []
    warnings: list[str] = []
    first_name = lead.first_name.strip()
    # Honorifics and trailing hyphens in the stored name ("Mr. Nagaraj -") must not break matching.
    name_core = _clean_name(first_name)
    first_line = next((line for line in email.body.splitlines() if line.strip()), "")
    greeting = _GREETING_LINE.match(first_line)
    if greeting and not _same_name(greeting.group(1), first_name):
        failures.append("The greeting does not use this lead's first name")
    if not _word_pattern(name_core).search(email.body):
        failures.append("This lead's first name does not appear in the email")
    for text in _ai_texts(email):
        for match in _ADDRESSED_NAME.finditer(text):
            if not _same_name(match.group(1), first_name):
                failures.append(f"The text addresses someone else: {match.group(0)}")
        for match in _COMPANY_PHRASE.finditer(text):
            phrase = match.group(1)
            if _company_matches(phrase, lead.company_name) or _is_lead_role_text(phrase, lead):
                continue
            finding = f"Another company is named: {phrase}"
            is_legal_form = phrase.split()[-1].casefold() in _LEGAL_SUFFIX_SET
            (failures if is_legal_form else warnings).append(finding)
    return _outcome(ValidatorCheck.LEAD_IDENTITY, failures, warnings)


# --- Check 5: sourced claims ---


def _lead_source_text(lead: LeadFacts) -> str:
    """Every fact about the lead, as one text claims may be traced to."""
    parts = [
        lead.first_name,
        lead.job_title,
        lead.seniority,
        lead.department,
        lead.location,
        lead.company_name,
        lead.industry,
        lead.funding_stage,
        *lead.technologies,
    ]
    if lead.employee_count is not None:
        parts.append(str(lead.employee_count))
    return "\n".join(part for part in parts if part)


def _number_core(token: str) -> str:
    """The digits of a number without thousands commas ("1,000" and "1000" are one number)."""
    return token.replace(",", "").rstrip(".")


def check_supported_claims(
    email: DraftedEmail, lead: LeadFacts, knowledge_bodies: Iterable[str]
) -> CheckOutcome:
    """Check 5: numbers, case-study talk and cued client names need a source (Fail).

    Only AI-written text is scanned (`_ai_texts`); the fixed sections are admin wording. Meeting
    durations such as "15-minute" are ignored.

    A source is the lead's own facts or an approved knowledge item supplied for this draft
    (D-086). The cue list for client names is a heuristic, so a harmless number may be flagged;
    that costs one regeneration or a rep edit, which is the safe side (M4-A3 decision 3).
    """
    source = "\n".join([_lead_source_text(lead), *knowledge_bodies])
    source_numbers = {_number_core(m.group(0)) for m in _NUMBER.finditer(source)}
    source_normalized = _normalize(source)
    failures: list[str] = []
    for text in _ai_texts(email):
        # Durations are removed first so "15-minute call" is not an unsourced number; stats,
        # percentages, amounts and counts still are.
        for match in _NUMBER.finditer(_DURATION.sub(" ", text)):
            if _number_core(match.group(0)) not in source_numbers:
                failures.append(f"Unsourced number: {match.group(0)}")
        if _CASE_STUDY.search(text) and not _CASE_STUDY.search(source):
            failures.append("Mentions a case study that no approved source contains")
        for match in _CLIENT_CUE.finditer(text):
            name = _normalize(match.group(1))
            if name not in source_normalized and not any(n in name for n in ALWAYS_ALLOWED_NAMES):
                failures.append(f"Unsourced client name: {match.group(1)}")
    return _outcome(ValidatorCheck.SUPPORTED_CLAIMS, failures)


# --- Check 6: offerings and banned phrases ---


def check_offerings_and_banned_phrases(
    email: DraftedEmail, banned_words: Iterable[str]
) -> CheckOutcome:
    """Check 6: no banned phrase and no service Alphaleo does not offer (Fail).

    Matching is case-insensitive on whole words or phrases, so "100%" and "guarantee" are
    caught but "guaranteed" inside another word is judged by the admin's list. An empty banned
    list passes that half.
    """
    texts = _ai_texts(email)
    failures = [
        f"Banned phrase: {term}"
        for term in banned_words
        if term.strip() and any(_word_pattern(term.strip()).search(text) for text in texts)
    ]
    not_offered = [
        term
        for term in NOT_OFFERED_TERMS
        if any(_word_pattern(term).search(text) for text in texts)
    ]
    if not_offered:
        failures.append(
            f"Mentions a service Alphaleo does not offer ({', '.join(not_offered)}); "
            f"offerings: {'; '.join(ALPHALEO_OFFERINGS)}"
        )
    return _outcome(ValidatorCheck.OFFERINGS_AND_BANNED_PHRASES, failures)


# --- Check 7: links and attachments ---


def check_no_links_or_attachments(
    email: DraftedEmail, attachment_names: tuple[str, ...] = ()
) -> CheckOutcome:
    """Check 7: no URL, domain or mailto link in the AI text; attachment wording only with files.

    Links always fail. Attachment wording ("attached", "enclosed") fails unless the campaign has
    approved attachments for this email (T-218); then the check passes and its message lists the
    file names so the reviewer sees what goes out.
    """
    failures: list[str] = []
    for text in _ai_texts(email):
        failures += [f"Contains a link: {m.group(0)}" for m in _LINK.finditer(text)]
        if not attachment_names:
            failures += [
                f"Mentions an attachment: {m.group(0)}" for m in _ATTACHMENT_WORD.finditer(text)
            ]
    outcome = _outcome(ValidatorCheck.NO_LINKS_OR_ATTACHMENTS, failures)
    if attachment_names and outcome.status is CheckStatus.PASSED:
        return CheckOutcome(
            ValidatorCheck.NO_LINKS_OR_ATTACHMENTS,
            CheckStatus.PASSED,
            f"Attachments sent with this email: {', '.join(attachment_names)}",
        )
    return outcome


# --- Check 8: style ---


def check_formatting(email: DraftedEmail) -> CheckOutcome:
    """Check 8: no ALL-CAPS shouting and at most one exclamation mark (Warning)."""
    texts = _ai_texts(email)
    warnings = [
        f"All-caps word: {match.group(0)}"
        for text in texts
        for match in _ALL_CAPS_WORD.finditer(text)
        if match.group(0) not in ALLOWED_ACRONYMS
    ]
    exclamations = sum(text.count("!") for text in texts)
    if exclamations > MAX_EXCLAMATION_MARKS:
        warnings.append(f"{exclamations} exclamation marks; at most {MAX_EXCLAMATION_MARKS}")
    return _outcome(ValidatorCheck.FORMATTING, warnings=warnings)


# --- Check 9: eligibility ---


def check_opt_out_and_eligibility(session: Session, person_id: uuid.UUID) -> CheckOutcome:
    """Check 9: ask the one eligibility service again (D-086, D-011).

    Any blocking reason is a Fail listing every reason; a person who no longer exists (erased,
    D-099) is a Fail. The eligibility service's unverified-email caution (D-042) is deliberately
    NOT turned into a Warning here for now (T-296), so a lead whose only address is unverified
    still passes check 9 and can be bulk-approved. The caution still shows in search and exports.
    """
    person = session.get(Person, person_id)
    if person is None:
        return _outcome(
            ValidatorCheck.OPT_OUT_AND_ELIGIBILITY, ["The lead no longer exists in the database"]
        )
    result = check_eligibility(session, person, build_context(session))
    reasons = [f"Not eligible: {reason.value}" for reason in result.reasons]
    return _outcome(ValidatorCheck.OPT_OUT_AND_ELIGIBILITY, reasons)


# --- Loading what the checks compare against ---


def load_structure_spec(session: Session, step: int) -> StructureSpec:
    """Load the structure for an email step (1 first email, 2 and 3 follow-ups).

    Raises:
        ValidatorSetupError: the step is not 1 to 3 or its structure has not been seeded.
    """
    steps = list(EmailStructureStep)
    if not 1 <= step <= len(steps):
        raise ValidatorSetupError(f"Unknown email step: {step}")
    structure = session.scalars(
        select(EmailStructure).where(EmailStructure.step == steps[step - 1])
    ).first()
    if structure is None:
        raise ValidatorSetupError(f"No email structure is configured for step {step}")
    sections = session.scalars(
        select(StructureSection)
        .where(StructureSection.structure_id == structure.id)
        .order_by(StructureSection.position)
    )
    return StructureSpec(
        min_words=structure.min_words,
        max_words=structure.max_words,
        sections=tuple(
            SectionSpec(s.name, s.kind, s.content, s.max_chars, s.is_optional) for s in sections
        ),
    )


def _load_banned_words(session: Session) -> tuple[str, ...]:
    """The voice's banned words, or none when the voice has not been seeded."""
    voice = session.scalars(select(VoiceSetting)).first()
    return tuple(voice.banned_words) if voice is not None else ()


def _load_knowledge_bodies(
    session: Session, item_ids: Iterable[uuid.UUID]
) -> Mapping[uuid.UUID, str]:
    """Bodies of the supplied knowledge items that are still approved (retired are no source)."""
    ids = list(item_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(KnowledgeItem.id, KnowledgeItem.body).where(
            KnowledgeItem.id.in_(ids), KnowledgeItem.status == KnowledgeItemStatus.APPROVED
        )
    )
    return {item_id: body for item_id, body in rows}


def run_validators(session: Session, request: ValidationRequest) -> list[CheckOutcome]:
    """Run all nine checks on one email and return exactly nine outcomes in check order.

    Args:
        session: Open session; only reads happen.
        request: The email, its lead, the allowed knowledge item IDs and the person ID.

    Returns:
        One CheckOutcome per ValidatorCheck, in the enum's order.

    Raises:
        ValidatorSetupError: the email's structure is missing (see load_structure_spec).
    """
    email, lead = request.draft, request.lead
    structure = load_structure_spec(session, email.step)
    knowledge_bodies = _load_knowledge_bodies(session, request.allowed_knowledge_item_ids)
    return [
        check_required_sections(email, structure),
        check_length_limits(email, structure),
        check_no_placeholders(email),
        check_lead_identity(email, lead),
        check_supported_claims(email, lead, knowledge_bodies.values()),
        check_offerings_and_banned_phrases(email, _load_banned_words(session)),
        check_no_links_or_attachments(email, request.attachment_names),
        check_formatting(email),
        check_opt_out_and_eligibility(session, request.person_id),
    ]
