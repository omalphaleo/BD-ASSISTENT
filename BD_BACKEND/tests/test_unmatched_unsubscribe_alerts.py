"""Tests of the bell alert for an unsubscribe email from an unknown sender (D-080, T-661).

Needed because this is the only trace such an email leaves: it must be raised exactly once, opt
nobody out and keep no subject or body, while other unmatched mail stays dropped. Runs the real
poll on PostgreSQL with a fake mail source; data is synthetic.
"""

from factories.core import make_user
from factories.mail import SentSequence, make_sent_sequence
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.compliance.models import OptOut
from app.core.clock import now
from app.core.models import User, UserRole
from app.mail.models import InboundMessage
from app.mail.poller import poll_mailbox
from app.mail.reply_contracts import InboundCandidate
from app.notifications.models import Notification, NotificationType
from app.notifications.unsubscribe_alerts import OPT_OUTS_LINK
from app.outreach.models import Mailbox

STRANGER = "alias@nowhere.example"


class ListSource:
    """Stands in for a MailSource: returns the same mail on every poll."""

    def __init__(self, *candidates: InboundCandidate) -> None:
        self._candidates = list(candidates)

    def poll(self, mailbox: Mailbox) -> list[InboundCandidate]:
        """Return the candidates given."""
        return list(self._candidates)


def _setup(db: Session, *, owned: bool = True) -> tuple[SentSequence, Mailbox, User | None]:
    """A sent sequence whose mailbox has an owner (or is shared)."""
    sequence = make_sent_sequence(db)
    mailbox = db.get(Mailbox, sequence.thread.mailbox_id)
    assert mailbox is not None
    owner = make_user(db) if owned else None
    mailbox.owner_id = owner.id if owner else None
    db.flush()
    return sequence, mailbox, owner


def _mail(mailbox: Mailbox, sender: str, subject: str = "Unsubscribe") -> InboundCandidate:
    """A new email matching no thread."""
    return InboundCandidate(
        mailbox_id=mailbox.id,
        internet_message_id="<new@nowhere.example>",
        from_address=sender,
        subject=subject,
        body_text="Private body words",
        received_at=now(),
    )


def _alerts(db: Session) -> list[Notification]:
    """Every alert of this kind."""
    kind = NotificationType.UNMATCHED_UNSUBSCRIBE
    return list(db.scalars(select(Notification).where(Notification.type == kind)))


def test_an_unknown_sender_creates_one_alert_and_no_opt_out(db_session: Session) -> None:
    """The mailbox owner gets the address and a link; nothing else of the email is kept."""
    _, mailbox, owner = _setup(db_session)
    candidate = _mail(mailbox, "  Alias@Nowhere.Example ")
    poll_mailbox(db_session, mailbox, ListSource(candidate))

    alert = _alerts(db_session)[0]
    assert len(_alerts(db_session)) == 1
    assert owner is not None and alert.user_id == owner.id
    assert alert.title == (
        f"Unsubscribe request from {STRANGER}. We could not match it to a lead. "
        "Check your mailbox and add the opt-out by hand."
    )
    assert alert.link == OPT_OUTS_LINK
    assert alert.created_at == candidate.received_at
    assert db_session.scalars(select(OptOut)).all() == []
    assert db_session.scalars(select(InboundMessage)).all() == []


def test_a_repeat_poll_creates_no_second_alert(db_session: Session) -> None:
    """The same email read again adds nothing, even after the alert was read."""
    _, mailbox, _ = _setup(db_session)
    source = ListSource(_mail(mailbox, STRANGER))
    poll_mailbox(db_session, mailbox, source)
    _alerts(db_session)[0].read_at = now()
    poll_mailbox(db_session, mailbox, source)
    assert len(_alerts(db_session)) == 1


def test_a_known_lead_creates_no_alert(db_session: Session) -> None:
    """A lead's address is opted out as before, with no alert."""
    sequence, mailbox, _ = _setup(db_session)
    poll_mailbox(db_session, mailbox, ListSource(_mail(mailbox, sequence.address)))
    assert _alerts(db_session) == []
    assert db_session.scalars(select(OptOut.email_normalized)).all() == [sequence.address]


def test_other_unmatched_mail_creates_no_alert(db_session: Session) -> None:
    """A different subject from a stranger is dropped silently (D-016)."""
    _, mailbox, _ = _setup(db_session)
    poll_mailbox(db_session, mailbox, ListSource(_mail(mailbox, STRANGER, "Newsletter")))
    assert _alerts(db_session) == []


def test_a_shared_mailbox_alerts_the_active_admins(db_session: Session) -> None:
    """With no owner the request still reaches a person."""
    _, mailbox, _ = _setup(db_session, owned=False)
    admin = make_user(db_session, role=UserRole.ADMIN)
    poll_mailbox(db_session, mailbox, ListSource(_mail(mailbox, STRANGER)))
    assert admin.id in {alert.user_id for alert in _alerts(db_session)}
