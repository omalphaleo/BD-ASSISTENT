"""Turn a saved segment or a filter set into the leads of a campaign, with their eligibility.

Needed so campaign creation selects people exactly as the search page does and never defines
its own eligibility rule: the person ids come from leads.search.apply_filters and every blocking
reason comes from the SQL expressions of compliance.eligibility (D-065, D-066, D-067). The
campaigns service stores the result; this module only reads.
"""

import logging
import uuid
from collections.abc import Collection
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.compliance.contracts import EligibilityContext, EligibilityReason
from app.compliance.eligibility import build_context, reason_expression
from app.core.models import User
from app.core.permissions import is_owner
from app.leads.filters import FilterSet
from app.leads.models import Company, Person, Segment, SegmentVisibility
from app.leads.search import apply_filters
from app.leads.segments import SegmentNotFoundError

logger = logging.getLogger(__name__)

# Most leads one campaign may hold. [ASSUMPTION] the docs name no limit; it keeps one request,
# and the one draft job per lead that follows (M4-B3), bounded.
MAX_CAMPAIGN_LEADS = 10_000


class InvalidSegmentFiltersError(Exception):
    """The saved segment's stored filters no longer pass FilterSet validation."""


class TooManyLeadsError(Exception):
    """The selection holds more than MAX_CAMPAIGN_LEADS people."""


class NoSelectedLeadsFoundError(Exception):
    """None of the person ids a request named belongs to an existing lead."""


@dataclass(frozen=True, slots=True)
class SelectedLead:
    """One person picked for a campaign.

    Attributes:
        person_id: The person's id.
        reason: The first blocking EligibilityReason, or None when the person is eligible.
    """

    person_id: uuid.UUID
    reason: EligibilityReason | None


def resolve_filters(
    db: Session, actor: User, segment_id: uuid.UUID | None, filters: FilterSet | None
) -> FilterSet:
    """Return the FilterSet a campaign request names, loading the segment when one is given.

    Args:
        db: Open session; only reads happen.
        actor: The rep creating the campaign.
        segment_id: A saved segment id, or None.
        filters: Live search filters, or None. Exactly one of the two is set (the schema checks).

    Raises:
        SegmentNotFoundError: No such segment, or it is someone else's private segment.
        InvalidSegmentFiltersError: The stored filters no longer validate.
    """
    if filters is not None:
        return filters
    segment = db.get(Segment, segment_id) if segment_id else None
    # Same visibility as the segments module: own or shared; another rep's private segment
    # looks missing.
    if segment is None or not (
        is_owner(actor, segment.owner_id) or segment.visibility is SegmentVisibility.SHARED
    ):
        raise SegmentNotFoundError
    try:
        return FilterSet.model_validate(segment.filters)
    except ValidationError as error:
        # Log the id only: the stored filters can contain typed search terms.
        logger.warning("segment_filters_invalid", extra={"segment_id": str(segment.id)})
        raise InvalidSegmentFiltersError from error


def _matching_ids(
    db: Session,
    filters: FilterSet,
    ctx: EligibilityContext,
    *extra: ColumnElement[bool],
) -> list[uuid.UUID]:
    """Ids of the people a filter set matches, narrowed by extra conditions, in a stable order."""
    stmt = apply_filters(
        select(Person.id).select_from(Person).outerjoin(Company, Person.company_id == Company.id),
        filters,
        ctx,
    )
    return list(db.scalars(stmt.where(*extra).order_by(Person.id)))


def select_leads(db: Session, filters: FilterSet) -> list[SelectedLead]:
    """Select every person matching the filters and say who is excluded and why.

    Opted-out people are always included in the result as excluded (their reason is
    opted_out): the campaign keeps excluded leads with their reason (D-067), so the filters'
    "show opted-out" and "eligible only" switches are overridden here. One query per
    eligibility reason, not one per person; the first reason in EligibilityReason order wins.

    Args:
        db: Open session; only reads happen.
        filters: The validated search definition.

    Returns:
        One SelectedLead per matching person, ordered by person id.

    Raises:
        TooManyLeadsError: More than MAX_CAMPAIGN_LEADS people match.
    """
    return _select(db, filters, None)


def select_leads_by_ids(db: Session, person_ids: Collection[uuid.UUID]) -> list[SelectedLead]:
    """Select the leads a rep ticked, by id, with the same eligibility reasons as a search.

    The ids come from the client, so they are never trusted: each one is looked up, an id that
    belongs to no person is ignored (nobody is invented or added for it), and every person found
    goes through exactly the same reason expressions as select_leads, so opted-out and ineligible
    people are kept as excluded with their reason (D-065 to D-067). The response never repeats
    an id back, so a guessed id reveals nothing about whether it exists.

    Args:
        db: Open session; only reads happen.
        person_ids: The ticked person ids (the schema caps the list at MAX_CAMPAIGN_LEADS).

    Returns:
        One SelectedLead per existing person, ordered by person id.

    Raises:
        NoSelectedLeadsFoundError: None of the ids belongs to an existing person.
        TooManyLeadsError: More than MAX_CAMPAIGN_LEADS people were found.
    """
    leads = _select(db, FilterSet(), list(person_ids))
    if not leads:
        raise NoSelectedLeadsFoundError
    return leads


def _select(
    db: Session, filters: FilterSet, person_ids: Collection[uuid.UUID] | None
) -> list[SelectedLead]:
    """Shared body of select_leads and select_leads_by_ids (the eligibility logic lives once)."""
    ctx = build_context(db)
    wide = filters.model_copy(update={"show_opted_out": True, "eligible_only": False})
    # Narrowing happens in SQL on top of the filters, so an id can only pick people who exist.
    narrow = [Person.id.in_(person_ids)] if person_ids is not None else []
    matched = _matching_ids(db, wide, ctx, *narrow)
    if len(matched) > MAX_CAMPAIGN_LEADS:
        raise TooManyLeadsError
    first_reason: dict[uuid.UUID, EligibilityReason] = {}
    for reason in EligibilityReason:  # declaration order = display order
        blocked = _matching_ids(db, wide, ctx, reason_expression(reason, ctx), *narrow)
        for person_id in blocked:
            first_reason.setdefault(person_id, reason)
    return [SelectedLead(person_id, first_reason.get(person_id)) for person_id in matched]
