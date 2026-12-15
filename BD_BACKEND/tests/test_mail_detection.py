"""Tests of the fixed unsubscribe and bounce rules (M6-A3).

Needed because opt-outs and bounces are decided by rules before any AI call (D-080, D-096), so
every wording and every bounce kind needs a test. The rules are pure functions, so no database is
used. All wording and addresses are synthetic.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.mail.detection import detect_bounce, detect_unsubscribe, strip_quoted_history
from app.mail.models import BounceKind
from app.mail.reply_contracts import InboundCandidate


def _candidate(**overrides: object) -> InboundCandidate:
    """A plain reply from a prospect unless a field is overridden."""
    fields: dict[str, object] = {
        "mailbox_id": uuid4(),
        "internet_message_id": "<reply-1@prospect.example>",
        "from_address": "jane@acme.example",
        "subject": "Re: hello",
        "body_text": "Thanks for reaching out",
        "received_at": datetime(2026, 12, 14, 9, 0, tzinfo=UTC),
    }
    return InboundCandidate(**{**fields, **overrides})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "body",
    [
        "Please unsubscribe me.",
        "Remove me from your list",
        "Stop emailing me!",
        "Please stop contacting us",
        "I want to opt out",
        "Opt me out please",
    ],
)
def test_unsubscribe_wording_is_detected_in_the_body(body: str) -> None:
    """Each listed phrase in the sender's own text yields a signal that is not from the subject."""
    signal = detect_unsubscribe(_candidate(body_text=body))
    assert signal is not None and signal.in_subject is False


def test_unsubscribe_subject_is_detected() -> None:
    """The subject "Unsubscribe" alone is a signal, flagged as coming from the subject."""
    signal = detect_unsubscribe(_candidate(subject="Unsubscribe", body_text=""))
    assert signal is not None and signal.in_subject is True


@pytest.mark.parametrize(
    "body",
    [
        "Please don't unsubscribe me, I like the updates.",
        "I do not want to opt out.",
        "Never remove me from this list",
    ],
)
def test_negated_phrase_is_not_an_unsubscribe(body: str) -> None:
    """A negation in the same sentence cancels the phrase: no signal."""
    assert detect_unsubscribe(_candidate(body_text=body)) is None


def test_negation_in_an_earlier_sentence_does_not_cancel() -> None:
    """ "Not now. Unsubscribe me." keeps the request: the negation is in another sentence."""
    assert detect_unsubscribe(_candidate(body_text="Not now. Unsubscribe me.")) is not None


def test_quoted_history_is_ignored() -> None:
    """Our own "Unsubscribe" button text inside quoted history is not a request."""
    body = (
        "Sounds interesting.\n\n> Click to Unsubscribe\nOn Mon, Dec 14, Sales wrote:\nUnsubscribe"
    )
    assert detect_unsubscribe(_candidate(body_text=body)) is None
    assert strip_quoted_history(body).strip() == "Sounds interesting."


def test_ordinary_reply_is_not_an_unsubscribe() -> None:
    """An interested reply has no signal."""
    assert detect_unsubscribe(_candidate(body_text="Yes, send me details")) is None


def test_permanent_bounce_from_dsn_status() -> None:
    """A 5.1.1 DSN from the mail daemon is permanent and names the address and original id."""
    body = (
        "Final-Recipient: rfc822; Jane@Acme.Example\nAction: failed\nStatus: 5.1.1\n"
        "Message-ID: <sent-1@us.example>\n"
    )
    signal = detect_bounce(
        _candidate(from_address="MAILER-DAEMON@mx.example", subject="Undeliverable", body_text=body)
    )
    assert signal is not None
    assert signal.kind is BounceKind.PERMANENT
    assert signal.bounced_address == "jane@acme.example"
    assert signal.original_message_id == "<sent-1@us.example>"


def test_temporary_bounce_from_4xx_status() -> None:
    """A 4.4.1 status is temporary."""
    body = "Final-Recipient: rfc822; jane@acme.example\nStatus: 4.4.1\n"
    signal = detect_bounce(_candidate(from_address="postmaster@mx.example", body_text=body))
    assert signal is not None and signal.kind is BounceKind.TEMPORARY


def test_mailbox_full_text_is_temporary_even_with_a_5xx_status() -> None:
    """ "Mailbox full" wins over a 5.2.2 status: it is temporary (D-096)."""
    body = "Final-Recipient: rfc822; jane@acme.example\nStatus: 5.2.2\nThe mailbox is full."
    signal = detect_bounce(_candidate(from_address="mailer-daemon@mx.example", body_text=body))
    assert signal is not None and signal.kind is BounceKind.TEMPORARY


def test_user_unknown_text_without_status_is_permanent() -> None:
    """No status but "user unknown": permanent, with the address read from the body."""
    body = "Your message to bob@acme.example failed: user unknown."
    signal = detect_bounce(_candidate(from_address="mailer-daemon@mx.example", body_text=body))
    assert signal is not None and signal.kind is BounceKind.PERMANENT
    assert signal.bounced_address == "bob@acme.example"


def test_success_report_is_not_a_bounce() -> None:
    """A 2.0.0 delivery report is not reported as a bounce."""
    body = "Final-Recipient: rfc822; jane@acme.example\nAction: delivered\nStatus: 2.0.0"
    assert (
        detect_bounce(_candidate(from_address="mailer-daemon@mx.example", body_text=body)) is None
    )


def test_failure_notice_without_a_cause_is_not_a_bounce() -> None:
    """A notice that gives no status and no known reason is left to the ordinary path."""
    candidate = _candidate(from_address="mailer-daemon@mx.example", body_text="Something odd.")
    assert detect_bounce(candidate) is None


def test_ordinary_reply_mentioning_a_status_is_not_a_bounce() -> None:
    """A human reply that happens to contain "5.1.1" is not a bounce: no bounce marks."""
    assert detect_bounce(_candidate(body_text="Version 5.1.1 is great")) is None
