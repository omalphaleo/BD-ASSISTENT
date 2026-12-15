"""MockMailSource: a mailbox source that never has any mail (M6-A1).

Needed because M6 has no real mail connection (Microsoft Graph arrives in M7): the poller still
needs a MailSource to call. Simulated replies are injected straight into the pipeline by the
Simulate reply screen (mail/simulate.py), so polling the mock finds nothing. It opens no network
connection; the import guard in test_m5_imports.py covers every file under app/mail.
"""

from app.mail.reply_contracts import InboundCandidate
from app.outreach.models import Mailbox


class MockMailSource:
    """Implements `MailSource` with an always-empty inbox."""

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        """Return no mail: replies are simulated by injection, never polled (mock mode)."""
        return []
