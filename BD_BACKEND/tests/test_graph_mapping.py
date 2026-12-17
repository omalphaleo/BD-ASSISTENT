"""Tests for mail/graph_mapping.py: Graph message to InboundCandidate (M7-A6).

Needed to prove the one place that knows Graph's shape maps the Message-ID, thread headers and
body correctly and drops messages the pipeline could never match or store. Pure functions on
synthetic messages; no database and no network.
"""

import uuid
from datetime import UTC, datetime

from app.mail.graph_client import GraphMessage
from app.mail.graph_mapping import to_candidate
from app.mail.rendering import MATCH_HEADER

MAILBOX_ID = uuid.uuid4()
RECEIVED = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def _message(**overrides: object) -> GraphMessage:
    """A synthetic inbox message with every field a candidate needs; tests override one field."""
    fields: dict[str, object] = {
        "id": "AAMkSynth-1=",
        "internet_message_id": "<in-1@prospect.example>",
        "conversation_id": "AAQkSynthConv-1=",
        "is_draft": False,
        "received_at": RECEIVED,
        "sent_at": None,
        "subject": "Re: hello",
        "from_address": "prospect@prospect.example",
        "body_content": "Tell me more.",
    }
    return GraphMessage(**{**fields, **overrides})  # type: ignore[arg-type]


def test_maps_ids_body_and_thread_headers() -> None:
    """Headers are found ignoring case; References is split; the match token is read."""
    message = _message(
        headers=(
            ("in-reply-to", "<sent-1@mailbox.example>"),
            ("References", "<first@mailbox.example>  <sent-1@mailbox.example>"),
            (MATCH_HEADER.lower(), "token-1"),
        )
    )
    candidate = to_candidate(MAILBOX_ID, message)
    assert candidate is not None
    assert candidate.mailbox_id == MAILBOX_ID
    assert candidate.internet_message_id == "<in-1@prospect.example>"
    assert candidate.from_address == "prospect@prospect.example"
    assert candidate.subject == "Re: hello"
    assert candidate.body_text == "Tell me more."
    assert candidate.received_at == RECEIVED
    assert candidate.in_reply_to == "<sent-1@mailbox.example>"
    assert candidate.references == ("<first@mailbox.example>", "<sent-1@mailbox.example>")
    assert candidate.conversation_id == "AAQkSynthConv-1="
    assert candidate.match_token == "token-1"
    assert candidate.is_simulated is False


def test_missing_headers_leave_thread_fields_empty() -> None:
    """Graph returned no headers: the thread fields are empty and the conversation id remains."""
    candidate = to_candidate(MAILBOX_ID, _message())
    assert candidate is not None
    assert (candidate.in_reply_to, candidate.references, candidate.match_token) == (None, (), None)
    assert candidate.conversation_id == "AAQkSynthConv-1="


def test_unusable_messages_are_dropped() -> None:
    """A draft, or a message without Message-ID, sender or received time, maps to None."""
    assert to_candidate(MAILBOX_ID, _message(is_draft=True)) is None
    assert to_candidate(MAILBOX_ID, _message(internet_message_id=None)) is None
    assert to_candidate(MAILBOX_ID, _message(from_address=None)) is None
    assert to_candidate(MAILBOX_ID, _message(received_at=None)) is None
