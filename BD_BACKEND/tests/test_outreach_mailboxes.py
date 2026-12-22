"""Tests of mailbox administration on a real PostgreSQL (M5-A1).

Needed because every queued email is sent from a mailbox (D-002, D-013): only an admin manages
them, an address is unique and lowercase, an owner must be an active user, a mailbox is never
deleted, and one used by a running or paused campaign cannot be deactivated. A mailbox its owner
disconnected is marked and cannot be activated (T-665). Users are synthetic.
"""

import uuid

import pytest
from factories.campaigns import make_campaign
from factories.core import make_user
from factories.outreach import make_mailbox
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction, record
from app.campaigns.models import CampaignStatus
from app.campaigns.services import CampaignNotFoundError
from app.core.models import UserRole
from app.core.permissions import PermissionDeniedError
from app.outreach import mailboxes
from app.outreach.mailboxes import (
    CampaignMailboxLockedError,
    MailboxAddressError,
    MailboxAddressTakenError,
    MailboxChanges,
    MailboxDisconnectedError,
    MailboxInUseError,
    MailboxNotFoundError,
    MailboxNotUsableError,
    MailboxOwnerError,
)


def _admin(db: Session):
    """A synthetic admin user."""
    return make_user(db, role=UserRole.ADMIN)


def _audit(db: Session, action: str) -> list[AuditLog]:
    """Audit rows of one action."""
    return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def _disconnected(db: Session, mailbox_id: uuid.UUID) -> None:
    """Write the audit event a disconnect leaves; the row itself is already not connected."""
    record(
        db,
        action=AuditAction.MAILBOX_DISCONNECTED,
        object_type="mailbox",
        object_id=str(mailbox_id),
    )


def test_only_a_disconnected_mailbox_is_marked_not_one_added_by_hand(db_session: Session) -> None:
    """Both rows are not connected; only the one with a disconnect event is reported."""
    manual = make_mailbox(db_session)
    gone = make_mailbox(db_session, address="gone@example.com")
    _disconnected(db_session, gone.id)

    assert mailboxes.disconnected_ids(db_session, [manual, gone]) == {gone.id}


@pytest.mark.parametrize("was_active", [True, False])
def test_activating_a_disconnected_mailbox_is_refused(
    db_session: Session, was_active: bool
) -> None:
    """Activation raises and changes nothing, whether the row was still active or not."""
    admin = _admin(db_session)
    mailbox = make_mailbox(db_session)
    mailbox.is_active = was_active
    _disconnected(db_session, mailbox.id)
    changes = MailboxChanges(is_active=True, set_fields=frozenset({"is_active"}))

    with pytest.raises(MailboxDisconnectedError):
        mailboxes.update_mailbox(db_session, admin, mailbox.id, changes)

    assert mailbox.is_active is was_active
    assert _audit(db_session, "mailbox.updated") == []


def test_a_mailbox_added_by_hand_can_still_be_deactivated_and_activated(
    db_session: Session,
) -> None:
    """A mock-mode mailbox with no connection history toggles as before."""
    admin = _admin(db_session)
    mailbox = make_mailbox(db_session)

    for wanted in (False, True):
        changes = MailboxChanges(is_active=wanted, set_fields=frozenset({"is_active"}))
        updated = mailboxes.update_mailbox(db_session, admin, mailbox.id, changes)
        assert updated.is_active is wanted


def test_create_stores_trimmed_lowercase_address_and_audits_without_it(db_session: Session) -> None:
    """The address is normalised; the audit row names the mailbox id and flags, not the address."""
    admin = _admin(db_session)
    mailbox = mailboxes.create_mailbox(db_session, admin, "  Sales.One@Example.COM ")
    assert mailbox.address == "sales.one@example.com"
    assert mailbox.is_active is True
    row = _audit(db_session, "mailbox.created")[0]
    assert row.object_id == str(mailbox.id)
    assert "example.com" not in str(row.summary)


def test_create_with_owner_and_display_name(db_session: Session) -> None:
    """An active user of any role may own a mailbox (here a rep)."""
    admin = _admin(db_session)
    owner = make_user(db_session, role=UserRole.REP)
    mailbox = mailboxes.create_mailbox(
        db_session, admin, "m@example.com", display_name="Team", owner_id=owner.id
    )
    assert (mailbox.owner_id, mailbox.display_name) == (owner.id, "Team")


@pytest.mark.parametrize("address", ["", "nope", "a@b", "a b@example.com", "@example.com"])
def test_create_rejects_invalid_addresses(db_session: Session, address: str) -> None:
    """A malformed address raises MailboxAddressError and adds nothing."""
    with pytest.raises(MailboxAddressError):
        mailboxes.create_mailbox(db_session, _admin(db_session), address)
    assert _audit(db_session, "mailbox.created") == []


def test_duplicate_address_is_refused_case_insensitively(db_session: Session) -> None:
    """The same address in other letter case is refused and the session stays usable."""
    admin = _admin(db_session)
    mailboxes.create_mailbox(db_session, admin, "dup@example.com")
    with pytest.raises(MailboxAddressTakenError):
        mailboxes.create_mailbox(db_session, admin, "DUP@example.com")
    assert len(mailboxes.list_mailboxes(db_session, admin)) == 1


def test_owner_must_be_an_active_existing_user(db_session: Session) -> None:
    """An unknown or deactivated owner is refused on create and on update."""
    admin = _admin(db_session)
    inactive = make_user(db_session, is_active=False)
    with pytest.raises(MailboxOwnerError):
        mailboxes.create_mailbox(db_session, admin, "a@example.com", owner_id=inactive.id)
    with pytest.raises(MailboxOwnerError):
        mailboxes.create_mailbox(db_session, admin, "b@example.com", owner_id=uuid.uuid4())
    mailbox = make_mailbox(db_session)
    with pytest.raises(MailboxOwnerError):
        mailboxes.update_mailbox(
            db_session,
            admin,
            mailbox.id,
            MailboxChanges(owner_id=inactive.id, set_fields=frozenset({"owner_id"})),
        )


def test_update_sets_and_clears_the_owner(db_session: Session) -> None:
    """Sending owner_id null clears it; leaving the field out keeps it."""
    admin = _admin(db_session)
    rep = make_user(db_session)
    mailbox = make_mailbox(db_session)
    mailboxes.update_mailbox(
        db_session,
        admin,
        mailbox.id,
        MailboxChanges(owner_id=rep.id, set_fields=frozenset({"owner_id"})),
    )
    assert mailbox.owner_id == rep.id
    mailboxes.update_mailbox(
        db_session,
        admin,
        mailbox.id,
        MailboxChanges(display_name="Renamed", set_fields=frozenset({"display_name"})),
    )
    assert (mailbox.owner_id, mailbox.display_name) == (rep.id, "Renamed")
    mailboxes.update_mailbox(
        db_session,
        admin,
        mailbox.id,
        MailboxChanges(owner_id=None, set_fields=frozenset({"owner_id"})),
    )
    assert mailbox.owner_id is None


def test_update_audits_changed_field_names_and_skips_no_ops(db_session: Session) -> None:
    """The audit row lists field names; a request that changes nothing writes no row."""
    admin = _admin(db_session)
    mailbox = make_mailbox(db_session)
    changes = MailboxChanges(is_active=False, set_fields=frozenset({"is_active"}))
    mailboxes.update_mailbox(db_session, admin, mailbox.id, changes)
    mailboxes.update_mailbox(db_session, admin, mailbox.id, changes)
    rows = _audit(db_session, "mailbox.updated")
    assert [r.summary for r in rows] == [{"fields": ["is_active"]}]


def test_deactivate_and_reactivate_an_unused_mailbox(db_session: Session) -> None:
    """With no live campaign a mailbox can be switched off and on again; history stays."""
    admin = _admin(db_session)
    mailbox = make_mailbox(db_session)
    off = MailboxChanges(is_active=False, set_fields=frozenset({"is_active"}))
    on = MailboxChanges(is_active=True, set_fields=frozenset({"is_active"}))
    assert mailboxes.update_mailbox(db_session, admin, mailbox.id, off).is_active is False
    assert mailboxes.update_mailbox(db_session, admin, mailbox.id, on).is_active is True


@pytest.mark.parametrize("status", [CampaignStatus.RUNNING, CampaignStatus.PAUSED])
def test_deactivation_is_refused_while_a_live_campaign_uses_the_mailbox(
    db_session: Session, status: CampaignStatus
) -> None:
    """A running or paused campaign blocks deactivation; the mailbox stays active."""
    admin = _admin(db_session)
    mailbox = make_mailbox(db_session)
    make_campaign(db_session, mailbox_id=mailbox.id, status=status)
    with pytest.raises(MailboxInUseError):
        mailboxes.update_mailbox(
            db_session,
            admin,
            mailbox.id,
            MailboxChanges(is_active=False, set_fields=frozenset({"is_active"})),
        )
    assert mailbox.is_active is True


@pytest.mark.parametrize(
    "status", [CampaignStatus.DRAFT, CampaignStatus.APPROVED, CampaignStatus.COMPLETED]
)
def test_a_campaign_that_is_not_live_does_not_block_deactivation(
    db_session: Session, status: CampaignStatus
) -> None:
    """Draft, approved and completed campaigns do not send, so they do not block."""
    mailbox = make_mailbox(db_session)
    make_campaign(db_session, mailbox_id=mailbox.id, status=status)
    changes = MailboxChanges(is_active=False, set_fields=frozenset({"is_active"}))
    assert (
        mailboxes.update_mailbox(db_session, _admin(db_session), mailbox.id, changes).is_active
        is False
    )


def test_unknown_mailbox_is_not_found(db_session: Session) -> None:
    """Updating an id that does not exist raises MailboxNotFoundError."""
    with pytest.raises(MailboxNotFoundError):
        mailboxes.update_mailbox(db_session, _admin(db_session), uuid.uuid4(), MailboxChanges())


@pytest.mark.parametrize("role", [UserRole.REP])
def test_only_an_admin_manages_mailboxes(db_session: Session, role: UserRole) -> None:
    """The service itself refuses a rep, for reads and writes."""
    user = make_user(db_session, role=role)
    mailbox = make_mailbox(db_session)
    with pytest.raises(PermissionDeniedError):
        mailboxes.list_mailboxes(db_session, user)
    with pytest.raises(PermissionDeniedError):
        mailboxes.create_mailbox(db_session, user, "x@example.com")
    with pytest.raises(PermissionDeniedError):
        mailboxes.update_mailbox(db_session, user, mailbox.id, MailboxChanges())


# --- Multiple mailboxes per rep: choosing the sender of a campaign -----------------------------


def test_a_rep_lists_only_their_own_active_mailboxes(db_session: Session) -> None:
    """Two own mailboxes are listed oldest first; inactive, shared and other reps' are not."""
    rep = make_user(db_session)
    first = make_mailbox(db_session, owner=rep)
    second = make_mailbox(db_session, owner=rep)
    make_mailbox(db_session, owner=rep, is_active=False)
    make_mailbox(db_session)  # shared
    make_mailbox(db_session, owner=make_user(db_session))  # another rep's
    listed = mailboxes.list_own_mailboxes(db_session, rep)
    assert [m.id for m in listed] == [first.id, second.id]


def test_only_a_rep_lists_own_mailboxes(db_session: Session) -> None:
    """An admin is refused (the picker belongs to campaign authors)."""
    for role in (UserRole.ADMIN,):
        with pytest.raises(PermissionDeniedError):
            mailboxes.list_own_mailboxes(db_session, make_user(db_session, role=role))


def test_rep_assigns_one_of_several_mailboxes_and_it_is_audited(db_session: Session) -> None:
    """The chosen mailbox is stored on the campaign; the audit row has ids, not the address."""
    rep = make_user(db_session)
    make_mailbox(db_session, owner=rep)
    chosen = make_mailbox(db_session, owner=rep)
    campaign = make_campaign(db_session, owner=rep)
    result = mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, chosen.id)
    assert result.mailbox_id == chosen.id
    row = _audit(db_session, "campaign.mailbox_assigned")[0]
    assert row.object_id == str(campaign.id)
    assert "example.com" not in str(row.summary)


def test_assigning_the_same_mailbox_again_audits_nothing_more(db_session: Session) -> None:
    """A repeated identical choice is a no-op (idempotent)."""
    rep = make_user(db_session)
    mailbox = make_mailbox(db_session, owner=rep)
    campaign = make_campaign(db_session, owner=rep)
    mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, mailbox.id)
    mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, mailbox.id)
    assert len(_audit(db_session, "campaign.mailbox_assigned")) == 1


@pytest.mark.parametrize("kind", ["shared", "other_rep", "inactive", "unknown"])
def test_a_mailbox_the_rep_cannot_use_is_refused(db_session: Session, kind: str) -> None:
    """Shared, another rep's, inactive or unknown mailboxes raise MailboxNotUsableError."""
    rep = make_user(db_session)
    campaign = make_campaign(db_session, owner=rep)
    if kind == "shared":
        mailbox_id = make_mailbox(db_session).id
    elif kind == "other_rep":
        mailbox_id = make_mailbox(db_session, owner=make_user(db_session)).id
    elif kind == "inactive":
        mailbox_id = make_mailbox(db_session, owner=rep, is_active=False).id
    else:
        mailbox_id = uuid.uuid4()
    with pytest.raises(MailboxNotUsableError):
        mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, mailbox_id)
    assert campaign.mailbox_id is None


def test_another_rep_cannot_assign_a_mailbox_to_the_campaign(db_session: Session) -> None:
    """A campaign owned by someone else looks like it does not exist."""
    campaign = make_campaign(db_session, owner=make_user(db_session))
    other = make_user(db_session)
    mailbox = make_mailbox(db_session, owner=other)
    with pytest.raises(CampaignNotFoundError):
        mailboxes.assign_campaign_mailbox(db_session, other, campaign.id, mailbox.id)


@pytest.mark.parametrize("role", [UserRole.ADMIN])
def test_admin_cannot_assign_a_campaign_mailbox(db_session: Session, role: UserRole) -> None:
    """Only the authoring rep chooses the sender; the service refuses other roles."""
    campaign = make_campaign(db_session)
    with pytest.raises(PermissionDeniedError):
        mailboxes.assign_campaign_mailbox(
            db_session, make_user(db_session, role=role), campaign.id, uuid.uuid4()
        )


def test_the_mailbox_is_locked_once_the_campaign_runs(db_session: Session) -> None:
    """A running campaign's planned emails stay on their mailbox: the change is refused."""
    rep = make_user(db_session)
    mailbox = make_mailbox(db_session, owner=rep)
    campaign = make_campaign(db_session, owner=rep, status=CampaignStatus.RUNNING)
    with pytest.raises(CampaignMailboxLockedError):
        mailboxes.assign_campaign_mailbox(db_session, rep, campaign.id, mailbox.id)
