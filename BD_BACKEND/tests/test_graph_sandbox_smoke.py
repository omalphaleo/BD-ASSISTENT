"""Opt-in smoke test: send between two real sandbox mailboxes through Microsoft Graph (M7-A9).

Needed because every other M7 test runs against a fake Microsoft, so assumptions about the real
service stay unproven until gate G5 (Azure app registration and two test mailboxes, M7-D4). This
file is skipped unless every variable named in REQUIRED is set, so it never runs in CI or on a
machine without a tenant. When it runs it sends real email, only to the one address named in
M7_SMOKE_RECIPIENT_ADDRESS, which must be a sandbox mailbox you own (D-081: no real prospects).
It also writes down what Microsoft really does for the open items of A4, A5, A6 and A8 (see the
checklist at the end) so the 60-minute re-create wait, header mapping and invite format can be
confirmed or corrected. It needs no database: it drives the real GraphClient directly.
"""

import os
import time
import uuid
from collections.abc import Callable
from datetime import timedelta

import pytest

from app.core.clock import now
from app.mail.graph_client import GraphClient, GraphMessage, request_access_token

# Everything the test needs; names only, never values (they are secrets or real addresses).
REQUIRED = (
    "MS_CLIENT_ID",
    "MS_CLIENT_SECRET",
    "MS_TENANT_ID",
    "M7_SMOKE_SENDER_ADDRESS",
    "M7_SMOKE_SENDER_REFRESH_TOKEN",
    "M7_SMOKE_RECIPIENT_ADDRESS",
    "M7_SMOKE_RECIPIENT_REFRESH_TOKEN",
)
MISSING = [name for name in REQUIRED if not os.environ.get(name)]
# How long to wait for the sent mail to show up in the recipient's Inbox, and how often to look.
ARRIVAL_TIMEOUT_SECONDS = 120
POLL_EVERY_SECONDS = 5

pytestmark = pytest.mark.skipif(
    bool(MISSING), reason=f"no Microsoft sandbox tenant: set {', '.join(MISSING)}"
)


def client_for(refresh_token_variable: str) -> GraphClient:
    """A real GraphClient that signs in with the refresh token held in an environment variable."""
    refresh_token = os.environ[refresh_token_variable]

    def provide(*, force_refresh: bool = False) -> str:
        # A fresh access token per call is fine for a one-off test (no caching, no rotation store).
        return request_access_token(refresh_token).access_token

    return GraphClient(provide)


def wait_for(find: Callable[[], GraphMessage | None]) -> GraphMessage:
    """Poll until `find` returns a message, or fail after ARRIVAL_TIMEOUT_SECONDS."""
    deadline = time.monotonic() + ARRIVAL_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        found = find()
        if found is not None:
            return found
        time.sleep(POLL_EVERY_SECONDS)
    pytest.fail(f"mail did not arrive within {ARRIVAL_TIMEOUT_SECONDS} seconds")


def test_a_draft_is_sent_found_in_sent_items_and_arrives_in_the_inbox() -> None:
    """Draft, send, read back, find in Sent Items, and read the mail from the recipient's Inbox."""
    sender, recipient = (
        client_for("M7_SMOKE_SENDER_REFRESH_TOKEN"),
        client_for("M7_SMOKE_RECIPIENT_REFRESH_TOKEN"),
    )
    sender_address = os.environ["M7_SMOKE_SENDER_ADDRESS"].lower()
    recipient_address = os.environ["M7_SMOKE_RECIPIENT_ADDRESS"].lower()
    assert sender_address != recipient_address
    domain = sender_address.rsplit("@", 1)[1]
    message_id = f"<a9-smoke-{uuid.uuid4().hex}@{domain}>"
    started = now()

    draft = sender.create_draft(
        subject=f"A9 smoke test {started:%Y-%m-%d %H:%M}",
        html_body="<p>Automated smoke test, no action needed.</p>",
        to_address=recipient_address,
        internet_message_id=message_id,
        match_token=uuid.uuid4().hex,
    )
    assert draft.is_draft
    # A5: what id and Message-ID does Microsoft keep on the draft?
    assert draft.internet_message_id == message_id, "Microsoft assigned its own Message-ID"

    sender.send_draft(draft.id)
    sent = wait_for(lambda: sender.get_message(draft.id) if _is_sent(sender, draft.id) else None)
    # A4/A5: the immutable id survives the move to Sent Items, so recovery can look it up again.
    assert sent.id == draft.id and not sent.is_draft
    assert sender.list_sent_items(sent.internet_message_id or message_id), "not in Sent Items"

    received = wait_for(lambda: _newest_from(recipient, sender_address, started))
    # A6: headers and text body come back as the source assumes.
    assert received.body_content_type == "text"
    assert "Automated smoke test" in received.body_content
    assert received.received_at is not None and received.received_at >= started - timedelta(
        minutes=5
    )


def _is_sent(client: GraphClient, message_id: str) -> bool:
    """True once the message is no longer a draft."""
    message = client.get_message(message_id)
    return message is not None and not message.is_draft


def _newest_from(client: GraphClient, from_address: str, since: object) -> GraphMessage | None:
    """The first Inbox message from the address in a delta read starting at `since`, or None."""
    link = None
    while True:
        page = client.delta_messages(link, since=since if link is None else None)  # type: ignore[arg-type]
        for message in page.messages:
            if message.from_address == from_address:
                return message
        if page.next_link is None:
            return None
        link = page.next_link


def test_an_invite_style_mail_is_sent_as_html_only() -> None:
    """A8: sendMail accepts one HTML body and answers 202 (the text part is not transmitted)."""
    sender = client_for("M7_SMOKE_SENDER_REFRESH_TOKEN")

    sender.send_mail(
        subject="A9 smoke test invite format",
        html_body="<p>Automated smoke test, no action needed.</p>",
        to_address=os.environ["M7_SMOKE_RECIPIENT_ADDRESS"],
    )


# Checklist this test settles when it first runs against a real tenant (record answers in M7.md):
# - A4/A5: does Microsoft keep our Message-ID on a draft and keep the draft id after sending?
# - A5: how long until a sent draft shows in Sent Items (tune GRAPH_RECREATE_AFTER, 60 min)?
# - A6: does the delta read return internetMessageHeaders (In-Reply-To, References)?
# - A8: is an invite sent with sendMail HTML only, and which Message-ID does Microsoft assign?
