"""Markdown log of AI email generation: the prompt, its metadata and the parsed answer (T-680).

Needed so a person can read what was sent to the model and what came back for each draft;
ai/drafting.py and campaigns/tasks.py write to it. The file holds lead data in plain text, so logs/
is kept out of git and the Docker image, and erase-person does not clean it.
"""

import logging
import re
import threading
from pathlib import Path

from app.core.clock import now

logger = logging.getLogger(__name__)

# BD_BACKEND/logs (/srv/logs in the container). Tests point this at a temporary directory.
LOG_DIR = Path(__file__).resolve().parents[2] / "logs"
EMAIL_LOG_NAME = "email_generation_log.md"
EMAIL_LOG_TITLE = "# Email Generation Log (times are UTC)"
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"

# One lock for every Markdown log, so entries from concurrent jobs never interleave.
_lock = threading.Lock()


def _ensure_header(path: Path, title: str, gap: str) -> None:
    """Create the log's directory, and write its title if the file is missing or empty.

    Opened for appending, so another process writing at the same moment is never truncated.

    The caller must hold the lock.

    Raises:
        OSError: the directory or file cannot be created or written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as log_file:
        if log_file.tell() == 0:
            log_file.write(f"{title}{gap}")


def _cell(value: str) -> str:
    """Make a value safe for one table cell or heading: escape pipes, turn newlines into <br>."""
    escaped = value.strip().replace("\\", "\\\\").replace("|", "\\|")
    return re.sub(r"\r\n|\r|\n", "<br>", escaped)


def _fenced(text: str) -> str:
    """Wrap text in a code block whose fence is longer than any backtick run inside it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


def _section_title(key: str) -> str:
    """Readable name of an output key: "proof_point" becomes "Proof Point"."""
    if key.lower() == "cta":
        return "Call to Action"
    return key.replace("_", " ").title() if key.islower() else key


def log_email_generation(
    *,
    prompt: str,
    lead_name: str,
    company_size: str,
    industry: str,
    tone: str,
    structured_output: dict[str, str],
    raw_output: str | None = None,
) -> None:
    """Append one generation to logs/email_generation_log.md; a write failure only warns.

    Args:
        prompt: The exact text sent to the model.
        lead_name: Name of the lead the email is for.
        company_size: Employee count, or a word such as "unknown".
        industry: The lead's industry.
        tone: The voice tone the draft was asked to use.
        structured_output: Parsed sections, name to text, in the order to show them. Lower-case
            keys are shown as titles; other keys are shown as given.
        raw_output: The model's unparsed answer, given when it could not be parsed.
    """
    timestamp = now().strftime(TIMESTAMP_FORMAT)
    lines = [
        f"## Entry — {timestamp} | {_cell(lead_name)}",
        "",
        "### Metadata",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **Timestamp** | `{timestamp}` |",
        f"| **Lead Name** | {_cell(lead_name)} |",
        f"| **Company Size** | {_cell(company_size)} |",
        f"| **Industry** | {_cell(industry)} |",
        f"| **Tone** | {_cell(tone)} |",
        "",
        "### Prompt",
        _fenced(prompt),
        "",
        "### AI Output (Structured)",
        "| Section | Content |",
        "| :--- | :--- |",
        *(
            f"| **{_cell(_section_title(key))}** | {_cell(value)} |"
            for key, value in structured_output.items()
        ),
        "",
    ]
    if raw_output is not None:
        lines += ["### Raw Output (not parsed)", _fenced(raw_output), ""]
    entry = "\n".join(lines) + "\n"

    append_entry(EMAIL_LOG_NAME, EMAIL_LOG_TITLE, entry)


def append_entry(file_name: str, title: str, entry: str, *, gap: str = "\n\n") -> None:
    """Append one finished entry to a Markdown log in LOG_DIR; a write failure only warns.

    `gap` follows the title in a new file; a table log passes one newline so rows join it.
    """
    path = LOG_DIR / file_name
    try:
        with _lock:
            _ensure_header(path, title, gap)
            # errors="replace": a broken character in model text must not lose the entry.
            with path.open("a", encoding="utf-8", errors="replace") as log_file:
                log_file.write(entry)
    except OSError as error:
        # Only the error class: the message of a logging failure must not carry lead data.
        logger.warning("markdown_log_failed error_class=%s", type(error).__name__)


def log_draft_job(*, sequence_id: str, seconds: float, outcome: str) -> None:
    """Append how long one draft job took; a write failure only warns.

    Args:
        sequence_id: The drafted sequence, to match the job with the application logs.
        seconds: Time from the job's start to its end, including AI waits and checks.
        outcome: The sequence status, "skipped" or "failed".
    """
    append_entry(
        EMAIL_LOG_NAME,
        EMAIL_LOG_TITLE,
        f"**Draft job** `{_cell(sequence_id)}` finished at `{now().strftime(TIMESTAMP_FORMAT)}`: "
        f"{_cell(outcome)}, took **{seconds:.2f} s**\n\n"
    )
