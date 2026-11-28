"""Read views of a lead and a company for the record pages (M3-B5, D-001, D-026).

Needed so the lead page and the company page can show everything stored about a person or a
company in one place: all addresses, phones and profiles, the company, the owner, the raw facts
(last contact, replied, bounced), the timeline, and which of the lead's addresses are opted out
(for the banner). It reads the tables directly and never calls the eligibility service: a "why
can't I contact this person?" panel is added later in the integration step (M3-B7). Everything
here is read-only and open to every BD user (D-001).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.compliance.models import OptOut
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission
from app.leads.flags import PersonNotFoundError
from app.leads.models import (
    Company,
    ContactChannel,
    LeadEvent,
    Person,
    PersonEmail,
    PersonPhone,
    SocialProfile,
)


class CompanyNotFoundError(Exception):
    """The company id does not exist."""


@dataclass(frozen=True, slots=True)
class PersonRecord:
    """Everything the lead page shows about one person, as database rows."""

    person: Person
    company: Company | None
    owner_email: str | None
    emails: list[PersonEmail]
    phones: list[PersonPhone]
    social_profiles: list[SocialProfile]
    opted_out_addresses: list[str]


@dataclass(frozen=True, slots=True)
class TimelineEntry:
    """One event on a lead's timeline, with the actor's address when there is one."""

    id: uuid.UUID
    event_type: str
    detail: Any
    actor_id: uuid.UUID | None
    actor_email: str | None
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class CompanyRecord:
    """Everything the company page shows about one company, as database rows."""

    company: Company
    channels: list[ContactChannel]
    people_total: int


@dataclass(frozen=True, slots=True)
class CompanyPerson:
    """One person of a company, with enough to recognise and open the lead."""

    id: uuid.UUID
    first_name: str
    last_name: str | None
    title: str | None
    owner_email: str | None
    last_contacted_at: datetime | None
    replied_at: datetime | None


def _require_view(actor: User) -> None:
    """Re-check VIEW_ALL_LEADS in the service so no other caller can skip it.

    Raises:
        PermissionDeniedError: If the actor's role does not grant it.
    """
    if not has_permission(actor, Permission.VIEW_ALL_LEADS):
        raise PermissionDeniedError


def get_person_record(db: Session, actor: User, person_id: uuid.UUID) -> PersonRecord:
    """Load one lead with its addresses, phones, profiles, company, owner and opt-out status.

    `opted_out_addresses` lists the lead's own addresses that have an active opt-out: the page
    shows a banner when it is not empty. Addresses come out primary first.

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        PersonNotFoundError: If the lead does not exist.
    """
    _require_view(actor)
    person = db.get(Person, person_id)
    if person is None:
        raise PersonNotFoundError
    company = db.get(Company, person.company_id) if person.company_id else None
    owner_email = db.scalar(select(User.email).where(User.id == person.owner_id))
    emails = list(
        db.scalars(
            select(PersonEmail)
            .where(PersonEmail.person_id == person_id)
            .order_by(PersonEmail.is_primary.desc(), PersonEmail.normalized_address)
        )
    )
    phones = list(
        db.scalars(
            select(PersonPhone)
            .where(PersonPhone.person_id == person_id)
            .order_by(PersonPhone.number)
        )
    )
    profiles = list(
        db.scalars(
            select(SocialProfile)
            .where(SocialProfile.person_id == person_id)
            .order_by(SocialProfile.network, SocialProfile.url)
        )
    )
    own_addresses = [email.normalized_address for email in emails]
    opted_out = sorted(
        db.scalars(
            select(OptOut.email_normalized).where(
                OptOut.email_normalized.in_(own_addresses), OptOut.removed_at.is_(None)
            )
        )
    )
    return PersonRecord(person, company, owner_email, emails, phones, profiles, opted_out)


def list_timeline(
    db: Session, actor: User, person_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[TimelineEntry], int]:
    """List a lead's timeline events, newest first, with the actor's address.

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        PersonNotFoundError: If the lead does not exist.
    """
    _require_view(actor)
    if db.get(Person, person_id) is None:
        raise PersonNotFoundError
    rows = db.execute(
        select(
            LeadEvent.id,
            LeadEvent.event_type,
            LeadEvent.detail,
            LeadEvent.actor_id,
            User.email,
            LeadEvent.occurred_at,
        )
        .outerjoin(User, User.id == LeadEvent.actor_id)
        .where(LeadEvent.person_id == person_id)
        .order_by(LeadEvent.occurred_at.desc(), LeadEvent.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = (
        db.scalar(
            select(func.count()).select_from(LeadEvent).where(LeadEvent.person_id == person_id)
        )
        or 0
    )
    return [TimelineEntry(*row) for row in rows], total


def get_company_record(db: Session, actor: User, company_id: uuid.UUID) -> CompanyRecord:
    """Load one company with its generic channels and the number of people it has.

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        CompanyNotFoundError: If the company does not exist.
    """
    _require_view(actor)
    company = db.get(Company, company_id)
    if company is None:
        raise CompanyNotFoundError
    channels = list(
        db.scalars(
            select(ContactChannel)
            .where(ContactChannel.company_id == company_id)
            .order_by(ContactChannel.channel_type, ContactChannel.value)
        )
    )
    people_total = (
        db.scalar(select(func.count()).select_from(Person).where(Person.company_id == company_id))
        or 0
    )
    return CompanyRecord(company, channels, people_total)


def list_company_people(
    db: Session, actor: User, company_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[CompanyPerson], int]:
    """List the people of a company by name, with owner and last contact.

    Raises:
        PermissionDeniedError: If the actor lacks VIEW_ALL_LEADS.
        CompanyNotFoundError: If the company does not exist.
    """
    _require_view(actor)
    if db.get(Company, company_id) is None:
        raise CompanyNotFoundError
    rows = db.execute(
        select(
            Person.id,
            Person.first_name,
            Person.last_name,
            Person.title,
            User.email,
            Person.last_contacted_at,
            Person.replied_at,
        )
        .outerjoin(User, User.id == Person.owner_id)
        .where(Person.company_id == company_id)
        .order_by(Person.last_name, Person.first_name, Person.id)
        .limit(limit)
        .offset(offset)
    ).all()
    total = (
        db.scalar(select(func.count()).select_from(Person).where(Person.company_id == company_id))
        or 0
    )
    return [CompanyPerson(*row) for row in rows], total
