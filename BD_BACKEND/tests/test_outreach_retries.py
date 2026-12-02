"""Unit tests of the retry schedule constants and the error class (M5-A7).

Needed because D-097 fixes the retry waits (30 minutes, 4 hours, 20 hours, four attempts in all)
and the stored error class must never carry an address or email text. No database is used; the
retry state machine itself is exercised through the send pipeline in test_outreach_sending.py.
"""

from datetime import timedelta

from app.outreach.retries import MAX_ATTEMPTS, RETRY_DELAYS, error_class_of


def test_the_retry_waits_and_attempt_count_follow_d_097() -> None:
    """30 minutes, 4 hours and 20 hours between tries, and four attempts in total."""
    assert RETRY_DELAYS == (timedelta(minutes=30), timedelta(hours=4), timedelta(hours=20))
    assert MAX_ATTEMPTS == 4


def test_the_error_class_is_the_exception_name_and_never_its_message() -> None:
    """A mail server error that names a recipient is stored as its class name only."""
    error = ConnectionError("550 jane@acme.example rejected")

    assert error_class_of(error) == "ConnectionError"
