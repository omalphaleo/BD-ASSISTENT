"""Request and response models for the lead record API under /people (Pydantic v2, M3-B2).

Needed so the status-flag endpoints have a fixed, documented shape in openapi.json and the
generated frontend client used by the flags control on the lead page. Later M3-B tasks (notes,
assignment, history) add their models to this file.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.leads.assignment import MAX_BULK_ASSIGN
from app.leads.models import (
    ContactChannelType,
    EmailType,
    EmailVerificationStatus,
    LeadStatusFlag,
    LeadStatusFlagType,
)
from app.leads.records import CompanyRecord, PersonRecord


class FlagResponse(BaseModel):
    """One flag currently set on a person, with who set it and when."""

    model_config = ConfigDict(from_attributes=True)

    flag_type: LeadStatusFlagType
    set_by: uuid.UUID | None
    set_at: datetime

    @classmethod
    def from_row(cls, row: LeadStatusFlag) -> "FlagResponse":
        """Build the response from a database row."""
        return cls.model_validate(row)


class FlagListResponse(BaseModel):
    """Every flag currently set on a person."""

    items: list[FlagResponse]

    @classmethod
    def from_rows(cls, rows: list[LeadStatusFlag]) -> "FlagListResponse":
        """Build the list response from database rows."""
        return cls(items=[FlagResponse.from_row(row) for row in rows])


class SetFlagRequest(BaseModel):
    """Body of POST /people/{id}/flags: which flag to set."""

    model_config = ConfigDict(extra="forbid")

    flag_type: LeadStatusFlagType


# --- Assignment and the Unassigned pool (M3-B3) --------------------------------------------


class UnassignedLeadResponse(BaseModel):
    """One lead without an owner."""

    id: uuid.UUID
    first_name: str
    last_name: str | None
    title: str | None
    company_name: str | None
    created_at: datetime


class UnassignedListResponse(BaseModel):
    """One page of unassigned leads."""

    items: list[UnassignedLeadResponse]
    total: int
    limit: int
    offset: int


class AssignLeadOwnerRequest(BaseModel):
    """Body of POST /people/{id}/owner: the user who becomes the owner."""

    model_config = ConfigDict(extra="forbid")

    owner_id: uuid.UUID
    confirm_reassign: bool = False


class BulkAssignOwnerRequest(BaseModel):
    """Body of POST /people/owner: the leads and the one user who becomes their owner."""

    model_config = ConfigDict(extra="forbid")

    person_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_BULK_ASSIGN)
    owner_id: uuid.UUID
    confirm_reassign: bool = False


class AssignLeadOwnerResponse(BaseModel):
    """How many leads changed owner and how many already had that owner."""

    assigned: int
    unchanged: int


# --- Notes, contact history and the same-account note (M3-B4) -------------------------------

MAX_NOTE_LENGTH = 5000


class NoteResponse(BaseModel):
    """One note on a lead, with its author."""

    id: uuid.UUID
    author_id: uuid.UUID
    author_email: str
    body: str
    created_at: datetime


class NoteListResponse(BaseModel):
    """One page of a lead's notes, newest first."""

    items: list[NoteResponse]
    total: int
    limit: int
    offset: int


class AddNoteRequest(BaseModel):
    """Body of POST /people/{id}/notes."""

    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)


class ContactEntryResponse(BaseModel):
    """One contact with a lead (D-026)."""

    id: uuid.UUID
    channel: str
    direction: str
    status: str
    occurred_at: datetime
    rep_id: uuid.UUID | None
    rep_email: str | None
    campaign_id: uuid.UUID | None


class ContactHistoryResponse(BaseModel):
    """One page of a lead's contact history, newest first."""

    items: list[ContactEntryResponse]
    total: int
    limit: int
    offset: int


class ColleagueResponse(BaseModel):
    """A colleague who already contacted people at the lead's company."""

    user_id: uuid.UUID
    email: str
    last_contact_at: datetime
    people_contacted: int


class SameAccountResponse(BaseModel):
    """Colleagues already engaging this lead's company; an empty list means no note (D-027)."""

    company_id: uuid.UUID | None
    colleagues: list[ColleagueResponse]


# --- Lead and company pages (M3-B5) ---------------------------------------------------------


class EmailAddressResponse(BaseModel):
    """One address of a lead."""

    address: str
    type: EmailType
    verification_status: EmailVerificationStatus
    is_primary: bool
    is_invalid: bool


class PhoneResponse(BaseModel):
    """One phone number of a lead."""

    number: str
    type: str | None


class SocialProfileResponse(BaseModel):
    """One social profile link of a lead."""

    network: str
    url: str


class CompanySummaryResponse(BaseModel):
    """The company of a lead, enough to link to its page."""

    id: uuid.UUID
    name: str
    domain: str | None


class PersonRecordResponse(BaseModel):
    """Everything the lead page shows about a person (raw facts, not eligibility)."""

    id: uuid.UUID
    first_name: str
    last_name: str | None
    title: str | None
    seniority: str | None
    department: str | None
    city: str | None
    state: str | None
    country: str | None
    timezone: str | None
    source_status: str | None
    source_stage: str | None
    lists: list[str]
    linkedin_url: str | None
    owner_id: uuid.UUID | None
    owner_email: str | None
    company: CompanySummaryResponse | None
    last_contacted_at: datetime | None
    replied_at: datetime | None
    email_bounced: bool
    created_at: datetime
    emails: list[EmailAddressResponse]
    phones: list[PhoneResponse]
    social_profiles: list[SocialProfileResponse]
    # Own addresses with an active opt-out; the page shows a banner when there are any.
    opted_out_addresses: list[str]

    @classmethod
    def from_record(cls, record: PersonRecord) -> "PersonRecordResponse":
        """Build the response from the service's rows."""
        person = record.person
        company = record.company
        return cls(
            id=person.id,
            first_name=person.first_name,
            last_name=person.last_name,
            title=person.title,
            seniority=person.seniority,
            department=person.department,
            city=person.city,
            state=person.state,
            country=person.country,
            timezone=person.timezone,
            source_status=person.source_status,
            source_stage=person.source_stage,
            lists=list(person.lists),
            linkedin_url=person.linkedin_url,
            owner_id=person.owner_id,
            owner_email=record.owner_email,
            company=(
                CompanySummaryResponse(id=company.id, name=company.name, domain=company.domain)
                if company
                else None
            ),
            last_contacted_at=person.last_contacted_at,
            replied_at=person.replied_at,
            email_bounced=person.email_bounced,
            created_at=person.created_at,
            emails=[
                EmailAddressResponse(
                    address=email.address,
                    type=email.type,
                    verification_status=email.verification_status,
                    is_primary=email.is_primary,
                    is_invalid=email.is_invalid,
                )
                for email in record.emails
            ],
            phones=[PhoneResponse(number=phone.number, type=phone.type) for phone in record.phones],
            social_profiles=[
                SocialProfileResponse(network=profile.network, url=profile.url)
                for profile in record.social_profiles
            ],
            opted_out_addresses=record.opted_out_addresses,
        )


class TimelineEntryResponse(BaseModel):
    """One event on a lead's timeline."""

    id: uuid.UUID
    event_type: str
    detail: Any
    actor_id: uuid.UUID | None
    actor_email: str | None
    occurred_at: datetime


class TimelineResponse(BaseModel):
    """One page of a lead's timeline, newest first."""

    items: list[TimelineEntryResponse]
    total: int
    limit: int
    offset: int


class ContactChannelResponse(BaseModel):
    """A generic company channel such as info@."""

    channel_type: ContactChannelType
    value: str


class CompanyRecordResponse(BaseModel):
    """Everything the company page shows about a company."""

    id: uuid.UUID
    name: str
    domain: str | None
    name_is_derived: bool
    industry: str
    naics: str | None
    sic: str | None
    employee_count: int | None
    annual_revenue: Decimal | None
    funding_stage: str | None
    latest_funding_round_type: str | None
    total_funding: Decimal | None
    latest_funding_date: datetime | None
    technologies: list[str]
    keywords: list[str]
    uses_salesforce: bool
    hq_city: str | None
    hq_state: str | None
    hq_country: str | None
    founded_year: int | None
    channels: list[ContactChannelResponse]
    people_total: int

    @classmethod
    def from_record(cls, record: CompanyRecord) -> "CompanyRecordResponse":
        """Build the response from the service's rows."""
        company = record.company
        return cls(
            id=company.id,
            name=company.name,
            domain=company.domain,
            name_is_derived=company.name_is_derived,
            industry=company.industry,
            naics=company.naics,
            sic=company.sic,
            employee_count=company.employee_count,
            annual_revenue=company.annual_revenue,
            funding_stage=company.funding_stage,
            latest_funding_round_type=company.latest_funding_round_type,
            total_funding=company.total_funding,
            latest_funding_date=company.latest_funding_date,
            technologies=list(company.technologies),
            keywords=list(company.keywords),
            uses_salesforce=company.uses_salesforce,
            hq_city=company.hq_city,
            hq_state=company.hq_state,
            hq_country=company.hq_country,
            founded_year=company.founded_year,
            channels=[
                ContactChannelResponse(channel_type=channel.channel_type, value=channel.value)
                for channel in record.channels
            ],
            people_total=record.people_total,
        )


class CompanyPersonResponse(BaseModel):
    """One person of a company."""

    id: uuid.UUID
    first_name: str
    last_name: str | None
    title: str | None
    owner_email: str | None
    last_contacted_at: datetime | None
    replied_at: datetime | None


class CompanyPeopleResponse(BaseModel):
    """One page of the people of a company."""

    items: list[CompanyPersonResponse]
    total: int
    limit: int
    offset: int
