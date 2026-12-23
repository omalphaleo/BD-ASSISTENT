"""Tests for how approval actions read on the campaign activity timeline (T-669).

Needed because one click on a whole-campaign request or approval writes one audit row per lead:
the timeline must show it once, grouped before paging, and name the lead for single-lead actions.
The real routes run against PostgreSQL; a fake engine stands in for the drafting engine; all
names are synthetic.
"""

from collections.abc import Iterator

import pytest
from csrf_client import CsrfTestClient
from factories.campaigns import FakeDraftingEngine, make_campaign, make_reviewable_sequence
from factories.core import make_user
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.models import AuditLog
from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign, CampaignLead, CampaignStatus, EmailSequence
from app.campaigns.review_api import get_review_engine
from app.config import get_settings
from app.core import services
from app.core.models import User, UserRole
from app.db import get_session
from app.leads.models import Person
from app.main import app as real_app
from app.outreach.control_api import get_monitor_engine


@pytest.fixture
def engine() -> FakeDraftingEngine:
    """The scripted stand-in for the drafting engine."""
    return FakeDraftingEngine()


@pytest.fixture
def app(db_session: Session, engine: FakeDraftingEngine) -> Iterator[FastAPI]:
    """The real app wired to the test's session and the fake engine."""

    def session_override() -> Iterator[Session]:
        yield db_session

    real_app.dependency_overrides[get_session] = session_override
    real_app.dependency_overrides[get_review_engine] = lambda: engine
    real_app.dependency_overrides[get_monitor_engine] = lambda: engine  # approve-all route
    yield real_app
    real_app.dependency_overrides.clear()


class _Flow:
    """A rep's campaign with named leads, and clients for the rep and an admin."""

    def __init__(self, db: Session, app: FastAPI, *names: str) -> None:
        self.db = db
        rep = make_user(db, name="Rita Rep")
        admin = make_user(db, role=UserRole.ADMIN, name="Alex Admin")
        self.campaign: Campaign = make_campaign(
            db, owner=rep, status=CampaignStatus.AWAITING_REVIEW
        )
        self.rep = self._client(app, rep)
        self.admin = self._client(app, admin)
        self.sequences: list[EmailSequence] = []
        self.people: list[Person] = []
        for name in names:
            sequence = make_reviewable_sequence(db, campaign=self.campaign)
            lead = db.get(CampaignLead, sequence.campaign_lead_id)
            person = db.get(Person, lead.person_id)
            person.first_name, person.last_name = name, "Lead"
            self.sequences.append(sequence)
            self.people.append(person)
        db.commit()

    def _client(self, app: FastAPI, user: User) -> TestClient:
        """A client signed in as the user through a real session cookie."""
        client = CsrfTestClient(app)
        token, _ = services.create_session(self.db, user)
        client.cookies.set(get_settings().session_cookie_name, token)
        return client

    def post(self, client: TestClient, path: str, **kwargs: object) -> None:
        """One action that must succeed."""
        response = client.post(path, **kwargs)
        assert response.status_code == 200, response.text

    def request_all(self) -> None:
        """The rep's whole-campaign request."""
        self.post(self.rep, f"/campaigns/{self.campaign.id}/request-approval")

    def approve_all(self) -> None:
        """The admin's whole-campaign approval."""
        self.post(self.admin, f"/campaigns/{self.campaign.id}/approve-all")

    def lead_action(self, client: TestClient, index: int, action: str, **kwargs: object) -> None:
        """A single-lead action."""
        self.post(client, f"/sequences/{self.sequences[index].id}/{action}", **kwargs)

    def request_lead(self, index: int) -> None:
        """The rep's single-lead request (the route lives under /campaigns)."""
        sequence_id = self.sequences[index].id
        self.post(self.rep, f"/campaigns/sequences/{sequence_id}/request-approval")

    def activity(self, **params: object) -> dict:
        """The approvals tab, without the backfilled sign-off row."""
        response = self.admin.get(
            f"/campaigns/{self.campaign.id}/activity",
            params={"group": "approvals", "limit": 200, **params},
        )
        assert response.status_code == 200
        return response.json()

    def titles(self) -> list[str]:
        """The sentences of the recorded approval events, newest first."""
        return [item["title"] for item in self.activity()["items"] if not item["backfilled"]]


def test_a_whole_campaign_request_and_approval_each_show_once(
    db_session: Session, app: FastAPI
) -> None:
    """Three leads: one request line and one approval line with the count."""
    flow = _Flow(db_session, app, "Ann", "Ben", "Cas")

    flow.request_all()
    flow.approve_all()

    assert flow.titles() == [
        "Whole campaign approved by Alex Admin (3 leads)",
        "Approval requested for the whole campaign by Rita Rep (3 leads)",
    ]


def test_single_lead_actions_name_the_lead(db_session: Session, app: FastAPI) -> None:
    """Every single-lead action is one line naming the lead; requests are stored as scope lead."""
    flow = _Flow(db_session, app, "Ann", "Ben", "Cas")
    ann = f"/sequences/{flow.sequences[0].id}"

    flow.request_lead(0)
    flow.lead_action(flow.admin, 0, "send-back", json={"feedback": "Shorter"})
    for index in (0, 1):
        flow.request_lead(index)
    for index in (0, 1):
        flow.lead_action(flow.admin, index, "approve")
    # There is no "remove approval" route: editing an approved email is what takes it away.
    edit = flow.rep.patch(f"{ann}/emails/1", json={"ai_sections": {"opening": "Changed"}})
    assert edit.status_code == 200, edit.text
    flow.lead_action(flow.rep, 2, "reject")
    flow.lead_action(flow.rep, 2, "undo-rejection")

    assert flow.titles() == [
        "Cas Lead's rejection was taken back by Rita Rep",
        "Cas Lead was rejected by Rita Rep: nothing will be sent",
        "Ann Lead's approval was cleared by Rita Rep's edit",
        "Ben Lead's emails were approved by Alex Admin",
        "Ann Lead's emails were approved by Alex Admin",
        "Approval requested for Ben Lead by Rita Rep",
        "Approval requested for Ann Lead by Rita Rep",
        "Ann Lead's emails were sent back with feedback by Alex Admin",
        "Approval requested for Ann Lead by Rita Rep",
    ]
    assert all(item["details"].get("names_actor") for item in flow.activity()["items"][:9])
    requests = [
        row.summary
        for row in db_session.scalars(
            select(AuditLog).where(
                AuditLog.action == AuditAction.SEQUENCE_APPROVAL_REQUESTED.value,
                AuditLog.object_id.in_([str(sequence.id) for sequence in flow.sequences]),
            )
        )
    ]
    assert [summary["scope"] for summary in requests] == ["lead"] * 3
    assert len({summary["action_id"] for summary in requests}) == 3  # one per click


def test_separate_requests_stay_separate_and_one_lead_is_singular(
    db_session: Session, app: FastAPI
) -> None:
    """A second whole-campaign request, right after the first, is its own line."""
    flow = _Flow(db_session, app, "Ann", "Ben")

    flow.request_all()
    flow.lead_action(flow.admin, 0, "send-back", json={"feedback": "Shorter"})
    flow.request_all()

    requests = [title for title in flow.titles() if title.startswith("Approval requested")]
    assert requests == [
        "Approval requested for the whole campaign by Rita Rep (1 lead)",
        "Approval requested for the whole campaign by Rita Rep (2 leads)",
    ]


def test_approve_all_counts_only_approved_leads(
    db_session: Session, app: FastAPI, engine: FakeDraftingEngine
) -> None:
    """One lead fails the final check: the line counts the other one, still as whole campaign."""
    flow = _Flow(db_session, app, "Ann", "Ben")
    flow.request_all()
    engine.ineligible_person_ids.add(flow.people[0].id)

    flow.approve_all()

    assert flow.titles()[0] == "Whole campaign approved by Alex Admin (1 lead)"


def test_groups_are_formed_before_paging(db_session: Session, app: FastAPI) -> None:
    """With one row per page each group is whole, and the total counts groups."""
    flow = _Flow(db_session, app, "Ann", "Ben", "Cas")
    flow.request_all()
    flow.approve_all()

    everything = flow.activity()
    pages = [flow.activity(limit=1, offset=n) for n in range(everything["total"])]

    assert [page["items"][0]["id"] for page in pages] == [
        item["id"] for item in everything["items"]
    ]
    assert everything["total"] == len(everything["items"])
    assert [p["items"][0]["details"].get("leads") for p in pages[:2]] == [3, 3]


def test_old_rows_without_an_action_id_are_not_grouped(db_session: Session, app: FastAPI) -> None:
    """Old approvals name each lead; old whole-campaign requests keep their wording."""
    flow = _Flow(db_session, app, "Ann", "Ben")
    admin = db_session.scalars(select(User).where(User.name == "Alex Admin")).one()
    for action, summary in (
        (AuditAction.SEQUENCE_APPROVAL_REQUESTED, {"scope": "campaign", "has_note": False}),
        (AuditAction.SEQUENCE_APPROVED, {"self_approved": False}),
    ):
        for sequence in flow.sequences:
            record(
                db_session,
                action=action,
                actor_user_id=admin.id,
                object_type="email_sequence",
                object_id=str(sequence.id),
                summary=summary,
            )
    db_session.commit()

    titles = flow.titles()

    assert sorted(titles) == [
        "Ann Lead's emails were approved by Alex Admin",
        "Approval requested for the whole campaign",
        "Approval requested for the whole campaign",
        "Ben Lead's emails were approved by Alex Admin",
    ]
