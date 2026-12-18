"""Test that two draft jobs finishing at the same moment still move the campaign on (M4-B3).

Needed because each job counts the sequences still generating before it flips the campaign to
awaiting review; without the row lock in finalize_campaign both could see "one left" and the
campaign would stay Generating forever. This test cannot use the usual rolled-back db_session
(a second connection would not see its rows), so it commits real rows on two connections and
deletes them afterwards (audit rows included). The fake engine's validation step waits on a
barrier so both jobs hold their sequence while the other finishes. Synthetic data only.
"""

import threading
from collections.abc import Iterator

import pytest
from factories.campaigns import FakeDraftingEngine, make_campaign, make_generating_sequence
from factories.core import make_user
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session

from app.ai import contracts
from app.audit.models import AuditLog
from app.campaigns.drafting import run_draft
from app.campaigns.models import (
    Campaign,
    CampaignLead,
    CampaignStatus,
    EmailSequence,
    SequenceStatus,
)
from app.core.models import User
from app.leads.models import Company, Person

BARRIER_TIMEOUT_SECONDS = 20


class _BarrierEngine(FakeDraftingEngine):
    """A fake engine whose first validation waits until both jobs have reached it."""

    def __init__(self, barrier: threading.Barrier) -> None:
        super().__init__()
        self._barrier = barrier

    def validate_email(
        self, session: Session, request: contracts.ValidationRequest
    ) -> list[contracts.CheckOutcome]:
        """Wait for the other job once, so both are in flight at the same time."""
        if not self.validation_requests:
            self._barrier.wait(timeout=BARRIER_TIMEOUT_SECONDS)
        return super().validate_email(session, request)


@pytest.fixture
def committed_campaign(migrated_engine: Engine) -> Iterator[tuple[Campaign, list]]:
    """A generating campaign with two generating sequences, committed; removed afterwards."""
    with Session(migrated_engine, expire_on_commit=False) as session:
        owner = make_user(session)
        campaign = make_campaign(session, owner=owner, status=CampaignStatus.GENERATING)
        sequences = [
            make_generating_sequence(session, campaign=campaign),
            make_generating_sequence(session, campaign=campaign),
        ]
        session.commit()
        # Remember exactly what was created so cleanup never touches other rows.
        person_ids = list(
            session.scalars(
                select(CampaignLead.person_id).where(CampaignLead.campaign_id == campaign.id)
            )
        )
        company_ids = list(
            session.scalars(select(Person.company_id).where(Person.id.in_(person_ids)))
        )
    try:
        yield campaign, sequences
    finally:
        try:
            # Normal triggers on: the campaign delete must cascade to leads, sequences, drafts
            # and validation results (ON DELETE CASCADE is enforced by triggers).
            with Session(migrated_engine) as cleanup:
                cleanup.execute(delete(Campaign).where(Campaign.id == campaign.id))
                cleanup.execute(delete(Person).where(Person.id.in_(person_ids)))
                cleanup.execute(delete(Company).where(Company.id.in_(company_ids)))
                cleanup.execute(delete(User).where(User.id == owner.id))
                cleanup.commit()
        finally:
            # run_draft writes campaign.* audit rows (T-537). audit_log is append-only, so this
            # separate transaction skips triggers (same technique as the migration tests) and
            # removes only this campaign's rows. It must NOT share the transaction above:
            # replica mode would also switch off the cascade triggers and orphan the children.
            with Session(migrated_engine) as audit_cleanup:
                audit_cleanup.execute(text("SET LOCAL session_replication_role = replica"))
                audit_cleanup.execute(
                    delete(AuditLog).where(
                        AuditLog.object_type == "campaign",
                        AuditLog.object_id == str(campaign.id),
                    )
                )
                audit_cleanup.commit()


def test_two_jobs_finishing_together_move_the_campaign_to_review(
    migrated_engine: Engine, committed_campaign: tuple[Campaign, list]
) -> None:
    """Both sequences end Ready and the campaign is Awaiting review, not stuck Generating."""
    campaign, sequences = committed_campaign
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def job(sequence_id: object) -> None:
        try:
            with Session(migrated_engine, expire_on_commit=False) as session:
                run_draft(session, sequence_id, _BarrierEngine(barrier))  # type: ignore[arg-type]
        except BaseException as error:  # collected and re-raised on the main thread below
            errors.append(error)

    threads = [threading.Thread(target=job, args=(sequence.id,)) for sequence in sequences]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=BARRIER_TIMEOUT_SECONDS * 2)

    assert not errors, errors
    with Session(migrated_engine) as session:
        assert session.get(Campaign, campaign.id).status is CampaignStatus.AWAITING_REVIEW  # type: ignore[union-attr]
        statuses = {session.get(EmailSequence, s.id).status for s in sequences}  # type: ignore[union-attr]
        assert statuses == {SequenceStatus.READY}
