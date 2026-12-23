"""Markdown log of every AI text request: its type, the response and any error (T-686).

Needed so a person can see what each AI call (filter, generation, classification, profile
fixing) returned or why it failed; ai/adapter.py calls log_ai_request() for every call. The
file can hold lead data in plain text, so logs/ stays out of git and the Docker image.
"""

from app.core.ai_email_logger import TIMESTAMP_FORMAT, _cell, _fenced, append_entry
from app.core.clock import now

REQUEST_LOG_NAME = "ai_request_log.md"
REQUEST_LOG_TITLE = "# AI Request Log (times are UTC)"

# The adapter's task name, to the words a reader looks for. An unknown task shows as itself.
REQUEST_TYPES = {
    "nl_search": "Filter",
    "draft_sequence": "Generation",
    "email_assist": "Email fixing",
    "field_assist": "Voice/profile fixing",
    "classify": "Classification",
}
HTTP_OK = 200


def status_code_of(error: BaseException) -> int | None:
    """The HTTP status of the first error in the cause chain that carries one, or None."""
    current: BaseException | None = error
    while current is not None:
        code = getattr(current, "status_code", None)
        if code is None:
            code = getattr(getattr(current, "response", None), "status_code", None)
        if isinstance(code, int):
            return code
        current = current.__cause__
    return None


def log_ai_request(
    *,
    task: str,
    model: str,
    attempts: int,
    seconds: float,
    response: str | None = None,
    error: BaseException | None = None,
) -> None:
    """Append one AI request to logs/ai_request_log.md; a write failure only warns.

    Args:
        task: The adapter's task name; decides the request type.
        model: The model asked.
        attempts: How many times the provider was called.
        seconds: Total time, including retry waits.
        response: The model's answer text, or None when it never answered.
        error: Why the request failed, or None on success. Its underlying cause supplies the
            error type and message, and the status code when the provider sent one.
    """
    timestamp = now().strftime(TIMESTAMP_FORMAT)
    request_type = REQUEST_TYPES.get(task, task.replace("_", " ").capitalize())
    # The adapter's providers chain the SDK or HTTP error, which says what really happened.
    cause = None if error is None else error.__cause__ or error
    # An answer, even an unusable one, means the HTTP request itself succeeded.
    code = HTTP_OK if response is not None else None
    if error is not None and response is None:
        code = status_code_of(error)
    rows = {
        "Timestamp": timestamp,
        "Request Type": request_type,
        "Task": task,
        "Model": model,
        "Result": "success" if error is None else "failed",
        "Attempts": str(attempts),
        "Duration": f"{seconds:.2f} s",
        "Status Code": "-" if code is None else str(code),
        "Error Type": "-" if cause is None else type(cause).__name__,
        "Error Message": "-" if cause is None else str(cause) or "-",
    }
    lines = [
        f"## Request — {timestamp} | {_cell(request_type)}",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        *(f"| **{name}** | {_cell(value)} |" for name, value in rows.items()),
        "",
        "### AI Response",
        "_No response._" if response is None else _fenced(response),
        "",
    ]
    append_entry(REQUEST_LOG_NAME, REQUEST_LOG_TITLE, "\n".join(lines) + "\n")
