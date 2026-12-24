"""Score saved email drafts and export a sample for human review (T-697).

Needed to compare prompt and setting changes on the same leads. It only reads: nothing is
drafted, sent or written to the database.

    python -m app.campaigns.export_drafts logs/scores/drafts.json
    python -m app.ai.score_drafts logs/scores/drafts.json --out logs/scores

The output files hold lead data, so keep them in logs/ (git-ignored). The scores are what code
can check; accuracy and role fit still need the person who reads the exported sample.
"""

import argparse
import csv
import json
import random
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from app.ai.contracts import LeadFacts
from app.ai.draft_rules import Violation, validate_draft
from app.ai.lead_cleaning import ROLE_ANGLES, RoleFamily, clean_lead, role_family

WEIGHTS: Final = {
    "subject": 0.10,
    "personalisation": 0.20,
    "relevance": 0.20,
    "accuracy": 0.30,
    "follow_ups": 0.10,
    "length_tone": 0.10,
}
FULL_MARKS: Final = 5.0
NAME_ONLY_CAP: Final = 3.5
REVIEW_SAMPLE: Final = 10
FORMULA_STARTS: Final = ("=", "+", "-", "@", "\t", "\r")
_PRESUMED = re.compile(r"\byou(r)? (likely|struggle|are facing|face|lack|challenges?)\b", re.I)
_RESULT_CLAIMS: Final = ("claim_phrase",)


@dataclass(frozen=True, slots=True)
class Score:
    """One lead's points (0 to 5 each) and weighted total."""

    subject: float
    personalisation: float
    relevance: float
    accuracy: float
    follow_ups: float
    length_tone: float
    total: float
    violations: tuple[str, ...]
    unsupported: int


def _wrong_role(text: str, family: RoleFamily) -> bool:
    """A sales pipeline pitch to a role whose angle is not about sales."""
    return "pipeline" in text and "pipeline" not in ROLE_ANGLES[family]


def score_draft(draft: Sequence[Mapping[str, str]], lead: LeadFacts) -> Score:
    """Apply the scoring table to one three-email draft.

    Args:
        draft: AI-written sections of the three emails, in step order.
        lead: the stored lead facts; they are cleaned here.
    """
    cleaned = clean_lead(lead)
    found: list[Violation] = validate_draft(draft, cleaned)
    codes = [v.code for v in found]
    text = " ".join(value for email in draft for value in email.values()).casefold()
    family = role_family(lead.job_title, lead.department)

    subject = FULL_MARKS - ("subject_long" in codes) - 1.5 * ("subject_generic" in codes)

    details = [cleaned.industry, cleaned.location, *cleaned.technologies]
    if cleaned.employee_count is not None:
        details.append(str(cleaned.employee_count))
    uses_detail = any(d and d.casefold() in text for d in details) or any(
        word in text for word in ROLE_ANGLES[family].split() if len(word) > 4
    )
    personalisation = FULL_MARKS if uses_detail else NAME_ONLY_CAP
    raw_code = "_" in text
    personalisation -= 1.0 * (raw_code or "third_person" in codes)
    personalisation -= 0.5 * bool(_PRESUMED.search(text))
    company = lead.company_name or ""
    personalisation -= 0.3 * (
        company.isupper()
        and len(company) > 3
        and any(company in v for e in draft for v in e.values())
    )

    relevance = FULL_MARKS - _wrong_role(text, family) - 0.4 * codes.count("sentence_long")

    unsupported = sum(v.unsupported for v in found)
    accuracy = FULL_MARKS - 1.5 * bool(unsupported)
    accuracy -= 1.5 * any(code in _RESULT_CLAIMS for code in codes)

    follow_ups = FULL_MARKS - ("follow_up_company" in codes) - 0.5 * ("follow_up_request" in codes)

    length_tone = FULL_MARKS - ("first_length" in codes) - ("opening_sentences" in codes)
    length_tone -= 0.5 * ("banned_word" in codes) + 0.5 * ("follow_up_long" in codes)

    points = {
        "subject": subject,
        "personalisation": personalisation,
        "relevance": relevance,
        "accuracy": accuracy,
        "follow_ups": follow_ups,
        "length_tone": length_tone,
    }
    points = {name: max(float(value), 0.0) for name, value in points.items()}
    total = round(sum(points[name] * weight for name, weight in WEIGHTS.items()), 2)
    return Score(**points, total=total, violations=tuple(codes), unsupported=unsupported)


def safe_cell(value: object) -> str:
    """A CSV cell that a spreadsheet will not run as a formula."""
    text = str(value)
    return f"'{text}" if text.startswith(FORMULA_STARTS) else text


def write_report(records: Sequence[Mapping[str, Any]], out: Path, seed: int | None = None) -> str:
    """Write scores.csv and review_sample.csv into `out`; return the summary line."""
    out.mkdir(parents=True, exist_ok=True)
    scored = []
    for record in records:
        facts = {**record["lead"], "technologies": tuple(record["lead"].get("technologies", ()))}
        scored.append((record, score_draft(record["emails"], LeadFacts(**facts))))

    columns = ["id", *WEIGHTS, "total", "violations"]
    with (out / "scores.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for record, score in scored:
            values = asdict(score)
            values["violations"] = " ".join(score.violations)
            writer.writerow([safe_cell(record["id"]), *(values[name] for name in columns[1:])])

    sample = random.Random(seed).sample(scored, min(REVIEW_SAMPLE, len(scored)))  # noqa: S311
    with (out / "review_sample.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "total", "lead", "email_1", "email_2", "email_3", "your_notes"])
        for record, score in sample:
            emails = [
                "\n".join(f"{name}: {value}" for name, value in email.items())
                for email in record["emails"]
            ]
            lead = json.dumps(record["lead"], ensure_ascii=False)
            row = [record["id"], score.total, lead, *emails, ""]
            writer.writerow([safe_cell(cell) for cell in row])

    if not scored:
        return "No complete drafts found."
    totals = [score.total for _, score in scored]
    return (
        f"leads={len(totals)} average={sum(totals) / len(totals):.2f} lowest={min(totals):.2f} "
        f"with_unsupported_claims={sum(score.unsupported > 0 for _, score in scored)}"
    )


def main(argv: Sequence[str] | None = None) -> None:
    """Read drafts from a JSON file and write the report."""
    parser = argparse.ArgumentParser(description="Score email drafts.")
    parser.add_argument("file", help='JSON list of {"id", "lead", "emails"}')
    parser.add_argument("--out", default="logs/scores", help="folder for the CSV files")
    args = parser.parse_args(argv)
    records = json.loads(Path(args.file).read_text(encoding="utf-8"))
    sys.stdout.write(write_report(records, Path(args.out)) + "\n")


if __name__ == "__main__":
    main()
