"""Tests for the opt-out service in app.compliance.opt_outs (M3-B1, D-066, D-067).

Needed because an opt-out is the only suppression with no override: addresses must be stored
normalized, a second active opt-out for one address must be refused, a removal must be soft
and carry a reason, only a manager or admin may remove, and every change must be audited
without copying the address or the reason into the audit log. Runs on the real test database
with a rolled-back session. All data is synthetic.
"""

from datetime import UTC, datetime

import pytest
from factories.compliance import make_opt_out
from factories.core import make_user
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction
from app.compliance import opt_outs
from app.compliance.models import OptOut, OptOutSource
from app.compliance.opt_outs import (
    OptOutAlreadyRemovedError,
    OptOutEmailError,
    OptOutExistsError,
    OptOutNotFoundError,
    OptOutReasonError,
    OptOutStatus,
)
from app.core.models import User, UserRole
from app.core.permissions import PermissionDeniedError


def _user(session: Session, role: UserRole = UserRole.REP) -> User:
    """A synthetic user with the given role."""
    return make_user(session, role=role)


def _audit_rows(session: Session, action: AuditAction) -> list[AuditLog]:
    """All audit rows of one action."""
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


# --- add -----------------------------------------------------------------------------------


def test_add_stores_a_trimmed_lowercase_manual_opt_out(db_session: Session) -> None:
    """The address is trimmed and lowercased, the source is manual and the creator is recorded."""
    rep = _user(db_session)

    row = opt_outs.add_opt_out(
        db_session, rep, email="  Jane.Doe@Example.COM ", reason="  asked to stop  "
    )

    assert row.email_normalized == "jane.doe@example.com"
    assert row.source is OptOutSource.MANUAL
    assert row.reason == "asked to stop"
    assert row.created_by == rep.id
    assert row.removed_at is None


def test_add_without_a_reason_is_allowed(db_session: Session) -> None:
    """A blank or missing reason is stored as null on add."""
    row = opt_outs.add_opt_out(db_session, _user(db_session), email="a@example.com", reason="   ")

    assert row.reason is None


@pytest.mark.parametrize("email", ["", "   ", "no-at-sign", "a@b", "a b@example.com", "x" * 320])
def test_add_rejects_an_invalid_address(db_session: Session, email: str) -> None:
    """Blank, shapeless or over-long addresses raise OptOutEmailError and store nothing."""
    with pytest.raises(OptOutEmailError):
        opt_outs.add_opt_out(db_session, _user(db_session), email=email, reason=None)

    assert db_session.scalars(select(OptOut)).all() == []


def test_add_refuses_an_address_that_is_already_opted_out(db_session: Session) -> None:
    """The same address in another case raises OptOutExistsError and the session stays usable."""
    rep = _user(db_session)
    opt_outs.add_opt_out(db_session, rep, email="dup@example.com", reason=None)

    with pytest.raises(OptOutExistsError):
        opt_outs.add_opt_out(db_session, rep, email="DUP@example.com", reason=None)

    assert db_session.scalar(select(OptOut).where(OptOut.email_normalized == "dup@example.com"))


def test_add_again_after_a_removal_makes_a_new_row(db_session: Session) -> None:
    """A removed address can opt out again; the earlier removal stays on record."""
    manager = _user(db_session, UserRole.MANAGER)
    first = opt_outs.add_opt_out(db_session, manager, email="back@example.com", reason=None)
    opt_outs.remove_opt_out(db_session, manager, first.id, reason="agreed by phone")

    second = opt_outs.add_opt_out(db_session, manager, email="back@example.com", reason="again")

    assert second.id != first.id
    assert first.removed_at is not None
    assert second.removed_at is None


def test_add_writes_an_audit_event_without_the_address(db_session: Session) -> None:
    """opt_out.added records the id, source and whether a reason was given, never the address."""
    rep = _user(db_session)

    row = opt_outs.add_opt_out(
        db_session, rep, email="private@example.com", reason="secret reason", ip_address="1.2.3.4"
    )

    (event,) = _audit_rows(db_session, AuditAction.OPT_OUT_ADDED)
    assert event.actor_user_id == rep.id
    assert event.object_id == str(row.id)
    assert event.summary == {"source": "manual", "reason_given": True}
    assert event.ip_address == "1.2.3.4"
    assert "private@example.com" not in str(event.summary)
    assert "secret reason" not in str(event.summary)


# --- remove --------------------------------------------------------------------------------


@pytest.mark.parametrize("role", [UserRole.MANAGER, UserRole.ADMIN])
def test_manager_and_admin_can_remove_softly(db_session: Session, role: UserRole) -> None:
    """Removal keeps the row and records when, by whom and why."""
    actor = _user(db_session, role)
    row = make_opt_out(db_session)

    removed = opt_outs.remove_opt_out(db_session, actor, row.id, reason="  customer asked  ")

    assert removed.removed_by == actor.id
    assert removed.removal_reason == "customer asked"
    assert removed.removed_at is not None
    assert db_session.get(OptOut, row.id) is not None


def test_a_rep_cannot_remove(db_session: Session) -> None:
    """A rep gets PermissionDeniedError and the opt-out stays active."""
    row = make_opt_out(db_session)

    with pytest.raises(PermissionDeniedError):
        opt_outs.remove_opt_out(db_session, _user(db_session), row.id, reason="nope")

    assert row.removed_at is None


@pytest.mark.parametrize("reason", ["", "   "])
def test_remove_needs_a_reason(db_session: Session, reason: str) -> None:
    """A blank reason raises OptOutReasonError and nothing changes."""
    row = make_opt_out(db_session)

    with pytest.raises(OptOutReasonError):
        opt_outs.remove_opt_out(
            db_session, _user(db_session, UserRole.MANAGER), row.id, reason=reason
        )

    assert row.removed_at is None


def test_remove_unknown_id_is_not_found(db_session: Session) -> None:
    """An id that does not exist raises OptOutNotFoundError."""
    import uuid

    with pytest.raises(OptOutNotFoundError):
        opt_outs.remove_opt_out(
            db_session, _user(db_session, UserRole.ADMIN), uuid.uuid4(), reason="x"
        )


def test_remove_twice_is_refused(db_session: Session) -> None:
    """A second removal raises OptOutAlreadyRemovedError and keeps the first removal's reason."""
    admin = _user(db_session, UserRole.ADMIN)
    row = make_opt_out(db_session)
    opt_outs.remove_opt_out(db_session, admin, row.id, reason="first")

    with pytest.raises(OptOutAlreadyRemovedError):
        opt_outs.remove_opt_out(db_session, admin, row.id, reason="second")

    assert row.removal_reason == "first"


def test_remove_writes_an_audit_event_without_the_reason(db_session: Session) -> None:
    """opt_out.removed records the id and a flag, not the free-text reason."""
    admin = _user(db_session, UserRole.ADMIN)
    row = make_opt_out(db_session)

    opt_outs.remove_opt_out(db_session, admin, row.id, reason="secret reason")

    (event,) = _audit_rows(db_session, AuditAction.OPT_OUT_REMOVED)
    assert event.actor_user_id == admin.id
    assert event.object_id == str(row.id)
    assert event.summary == {"source": "manual", "reason_given": True}


# --- list ----------------------------------------------------------------------------------


def _list(db: Session, **filters: object) -> tuple[list[OptOut], int]:
    """List as a rep with a wide page."""
    return opt_outs.list_opt_outs(db, _user(db), limit=50, offset=0, **filters)  # type: ignore[arg-type]


def test_list_defaults_to_active_opt_outs_newest_first(db_session: Session) -> None:
    """By default removed rows are hidden and the newest row comes first."""
    old = make_opt_out(db_session, created_at=datetime(2026, 1, 1, tzinfo=UTC))
    new = make_opt_out(db_session, created_at=datetime(2026, 6, 1, tzinfo=UTC))
    make_opt_out(
        db_session,
        removed_at=datetime(2026, 7, 1, tzinfo=UTC),
        removed_by=None,
        removal_reason="done",
    )

    rows, total = _list(db_session)

    assert [row.id for row in rows] == [new.id, old.id]
    assert total == 2


def test_list_status_removed_and_all(db_session: Session) -> None:
    """status=removed shows only removed rows and status=all shows both."""
    active = make_opt_out(db_session)
    gone = make_opt_out(db_session, removed_at=datetime(2026, 7, 1, tzinfo=UTC), removal_reason="r")

    removed_rows, _ = _list(db_session, status=OptOutStatus.REMOVED)
    all_rows, total = _list(db_session, status=OptOutStatus.ALL)

    assert [row.id for row in removed_rows] == [gone.id]
    assert {row.id for row in all_rows} == {active.id, gone.id}
    assert total == 2


def test_list_filters_by_address_reason_and_source(db_session: Session) -> None:
    """Search matches inside the address, reason matches inside the reason, source is exact."""
    target = make_opt_out(
        db_session,
        email_normalized="find.me@acme.example",
        reason="Unsubscribed by email",
        source=OptOutSource.REPLY,
    )
    make_opt_out(db_session, email_normalized="other@zzz.example", reason="manual note")

    by_address, _ = _list(db_session, search=" ACME ")
    by_reason, _ = _list(db_session, reason="unsubscribed")
    by_source, _ = _list(db_session, source=OptOutSource.REPLY)

    assert [row.id for row in by_address] == [target.id]
    assert [row.id for row in by_reason] == [target.id]
    assert [row.id for row in by_source] == [target.id]


def test_list_date_range_includes_the_whole_last_day(db_session: Session) -> None:
    """created_to is inclusive of its full day; created_from starts at midnight UTC."""
    from datetime import date

    inside = make_opt_out(db_session, created_at=datetime(2026, 3, 10, 23, 30, tzinfo=UTC))
    make_opt_out(db_session, created_at=datetime(2026, 3, 9, 23, 59, tzinfo=UTC))
    make_opt_out(db_session, created_at=datetime(2026, 3, 11, 0, 0, tzinfo=UTC))

    rows, total = _list(db_session, created_from=date(2026, 3, 10), created_to=date(2026, 3, 10))

    assert [row.id for row in rows] == [inside.id]
    assert total == 1


def test_list_pages_and_counts(db_session: Session) -> None:
    """limit and offset slice the list while total counts every match."""
    for _ in range(3):
        make_opt_out(db_session)

    rows, total = opt_outs.list_opt_outs(db_session, _user(db_session), limit=2, offset=2)

    assert len(rows) == 1
    assert total == 3
