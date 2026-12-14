"""Tests for the sequence-progress fields of the Leads search rows (T-248).

Needed because the Active Campaign column shows how far a lead is in its campaign's sequence:
`active_campaign_steps_sent`, `active_campaign_steps_total` (always 3) and
`active_campaign_sequence_finished`. Checked here: the counts per lead, the finished flag (true
only when something was queued and nothing is still waiting, whether the steps were sent or
cancelled), None without an active campaign, and that the whole page needs a single query for the
active campaigns however many leads it holds. Synthetic data on a real PostgreSQL; no network.
"""

from datetime import timedelta

from factories.campaigns import (
    make_campaign,
    make_campaign_lead,
    make_email_draft,
    make_email_sequence,
)
from factories.outreach import make_mailbox, make_outreach_message
from factories.search import make_eligible_person
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.campaigns.models import CampaignStatus
from app.content.models import EmailStructureStep
from app.core.clock import now
from app.leads.filters import FilterSet
from app.leads.models import Person
from app.leads.search import search_leads
from app.leads.search_schemas import SearchRow
from app.outreach.models import OutreachMessageStatus

STEPS = (
    EmailStructureStep.FIRST_EMAIL,
    EmailStructureStep.FOLLOW_UP_1,
    EmailStructureStep.FOLLOW_UP_2,
)
SENT = OutreachMessageStatus.SENT
PLANNED = OutreachMessageStatus.PLANNED
CANCELLED = OutreachMessageStatus.CANCELLED


def _lead_with_messages(db: Session, statuses: list[OutreachMessageStatus]) -> Person:
    """A lead in a live campaign with one queued message per given status, in step order.

    Stands in for a campaign that was started: the queue rows are what sending and cancelling
    leave behind. A SENT row gets a send slot and time, as the table's own checks require.
    """
    person = make_eligible_person(db)
    campaign = make_campaign(
        db,
        status=CampaignStatus.RUNNING,
        target_completion_date=(now() + timedelta(days=30)).date(),
    )
    lead = make_campaign_lead(db, campaign=campaign, person=person)
    sequence = make_email_sequence(db, campaign_lead=lead)
    mailbox = make_mailbox(db)
    for step, status in zip(STEPS, statuses, strict=False):
        draft = make_email_draft(db, sequence=sequence, step=step)
        extra: dict[str, object] = {}
        if status is SENT:
            extra = {"scheduled_for": now(), "sent_at": now()}
        make_outreach_message(db, draft=draft, mailbox=mailbox, status=status, **extra)
    return person


def _row(db: Session, person: Person) -> SearchRow:
    """The search row of one person."""
    result = search_leads(db, FilterSet(), limit=200, offset=0)
    return next(row for row in result.items if row.person_id == person.id)


def test_counts_sent_steps_and_reports_the_total(db_session: Session) -> None:
    """0, 1, 2 and 3 sent emails are counted per lead; the total is always 3."""
    people = {
        count: _lead_with_messages(db_session, [SENT] * count + [PLANNED] * (3 - count))
        for count in range(4)
    }

    for count, person in people.items():
        row = _row(db_session, person)
        assert row.active_campaign_steps_sent == count
        assert row.active_campaign_steps_total == 3


def test_finished_is_false_while_a_step_is_still_planned(db_session: Session) -> None:
    """One sent and two planned: the sequence is still running, not finished."""
    row = _row(db_session, _lead_with_messages(db_session, [SENT, PLANNED, PLANNED]))

    assert row.active_campaign_sequence_finished is False


def test_finished_is_true_when_every_step_was_sent(db_session: Session) -> None:
    """Three sent emails: nothing pending, so the sequence is finished with 3 of 3 sent."""
    row = _row(db_session, _lead_with_messages(db_session, [SENT, SENT, SENT]))

    assert (row.active_campaign_steps_sent, row.active_campaign_sequence_finished) == (3, True)


def test_finished_is_true_when_the_rest_was_cancelled(db_session: Session) -> None:
    """A reply cancelled the follow-ups: one sent, two cancelled, finished early."""
    row = _row(db_session, _lead_with_messages(db_session, [SENT, CANCELLED, CANCELLED]))

    assert (row.active_campaign_steps_sent, row.active_campaign_sequence_finished) == (1, True)


def test_nothing_queued_yet_is_not_finished(db_session: Session) -> None:
    """A campaign that has not started has no queue rows: 0 sent and not finished."""
    row = _row(db_session, _lead_with_messages(db_session, []))

    assert (row.active_campaign_steps_sent, row.active_campaign_sequence_finished) == (0, False)


def test_a_lead_without_an_active_campaign_has_none(db_session: Session) -> None:
    """No active campaign: all three fields are None."""
    row = _row(db_session, make_eligible_person(db_session))

    assert row.active_campaign_steps_sent is None
    assert row.active_campaign_steps_total is None
    assert row.active_campaign_sequence_finished is None


def test_messages_of_another_campaign_do_not_count(db_session: Session) -> None:
    """Sent emails from a different campaign of the same person are not counted here."""
    person = _lead_with_messages(db_session, [SENT])
    other = make_campaign(db_session, status=CampaignStatus.COMPLETED)
    other_lead = make_campaign_lead(db_session, campaign=other, person=person)
    draft = make_email_draft(
        db_session, sequence=make_email_sequence(db_session, campaign_lead=other_lead)
    )
    make_outreach_message(
        db_session,
        draft=draft,
        status=SENT,
        scheduled_for=now(),
        sent_at=now(),
        campaign_id=other.id,
    )

    assert _row(db_session, person).active_campaign_steps_sent == 1


def test_the_page_needs_one_active_campaign_query_for_all_leads(db_session: Session) -> None:
    """Ten leads in campaigns still run exactly one query that reads campaign_leads and messages."""
    for _ in range(10):
        _lead_with_messages(db_session, [SENT, PLANNED, PLANNED])
    captured: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        """Stand-in observer: keep the statements that read the send queue."""
        if "FROM campaign_leads" in statement and "outreach_messages" in statement:
            captured.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        search_leads(db_session, FilterSet(), limit=200, offset=0)
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert len(captured) == 1
