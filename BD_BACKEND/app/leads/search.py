"""Lead search: filters become paged rows, including the authenticated user's assigned view.

Needed so BD can find leads by industry, size, place, title, technology, revenue, funding,
Salesforce use and status flags (D-024, D-025, D-063), with the default view, badges and
paging the requirements describe (Q-LEADS-07, D-106). The query is built only from FilterSet
fields; eligibility rules and badges come from compliance.eligibility so search never
re-defines them. The assigned view adds server-side owner scoping and contact-history status.
Read-only: no writes and no audit event.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Select,
    Text,
    and_,
    exists,
    func,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import Session

# Narrow, read-only use of campaign tables for the "Active campaign" column (T-281).
from app.campaigns.models import Campaign, CampaignLead, CampaignStatus, EligibilityResult
from app.compliance.contracts import EligibilityContext, EligibilityReason, EligibilityWarning
from app.compliance.eligibility import (
    build_context,
    ineligible_expression,
    reason_expression,
    warning_expression,
)
from app.core.clock import now as clock_now
from app.core.models import User, UserRole
from app.core.visibility import viewable_owner_ids
from app.imports.models import RawRow
from app.leads.engagement import cooling_off_until
from app.leads.filters import (
    SIZE_BAND_RANGES,
    FilterSet,
    LeadStatus,
    SizeBand,
    SortDirection,
    SortField,
)
from app.leads.models import (
    Company,
    DuplicateCandidate,
    DuplicateStatus,
    LeadStatusFlag,
    LeadStatusFlagType,
    Person,
    PersonEmail,
    Touch,
)
from app.leads.search_schemas import (
    AssignedSearchResponse,
    AssignedSearchRow,
    Badge,
    CompanySummary,
    FilterOptionsResponse,
    OwnerSummary,
    PrimaryEmail,
    SearchResponse,
    SearchRow,
)

# Narrow, read-only use of the send queue to show sequence progress (T-248); models only.
from app.outreach.models import OutreachMessage, OutreachMessageStatus

# Most values one filter-options list returns; a longer list is cut and reported as truncated.
MAX_FILTER_OPTIONS = 500

LIKE_ESCAPE = "\\"

# The badges that come from blocking eligibility reasons; unverified email is a warning.
_BADGE_REASONS: dict[Badge, EligibilityReason] = {
    Badge.COOLING_OFF: EligibilityReason.COOLING_OFF,
    Badge.REPLIED: EligibilityReason.REPLIED,
    Badge.OPTED_OUT: EligibilityReason.OPTED_OUT,
}


# --- Filters: one small function per kind of match ---


def _escape_like(term: str) -> str:
    """Escape LIKE wildcards so a typed "50%" or "a_b" is matched literally."""
    return (
        term.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2)
        .replace("%", f"{LIKE_ESCAPE}%")
        .replace("_", f"{LIKE_ESCAPE}_")
    )


def _equals_any(column: ColumnElement[Any], values: Sequence[str]) -> ColumnElement[bool]:
    """Exact, case-insensitive match against any of the values."""
    return func.lower(column).in_([value.lower() for value in values])


def _contains_any(column: ColumnElement[Any], terms: Sequence[str]) -> ColumnElement[bool]:
    """Case-insensitive "contains" match against any of the terms."""
    return or_(*(column.ilike(f"%{_escape_like(t)}%", escape=LIKE_ESCAPE) for t in terms))


def _size_band_condition(bands: Sequence[SizeBand]) -> ColumnElement[bool]:
    """Employee count inside any chosen band (D-085); an unknown count matches no band."""
    clauses: list[ColumnElement[bool]] = []
    for band in bands:
        low, high = SIZE_BAND_RANGES[band]
        clause = Company.employee_count >= low
        if high is not None:
            clause = and_(clause, Company.employee_count <= high)
        clauses.append(clause)
    return or_(*clauses)


def _location_condition(
    person_column: ColumnElement[Any], company_column: ColumnElement[Any], values: Sequence[str]
) -> ColumnElement[bool]:
    """Match the person's own place OR the company headquarters (decision 4)."""
    return or_(_equals_any(person_column, values), _equals_any(company_column, values))


def _flag_exists(flags: Sequence[LeadStatusFlagType]) -> ColumnElement[bool]:
    """True when the person carries at least one of the flags."""
    return exists().where(
        LeadStatusFlag.person_id == Person.id, LeadStatusFlag.flag_type.in_(flags)
    )


def _in_running_campaign() -> ColumnElement[bool]:
    """True when the person is an eligible lead of a campaign whose status is Running.

    Only Running counts: a paused, waiting-for-approval or approved campaign does not. Excluded
    campaign leads were never contacted through the campaign, so they do not count either (the
    same rule as the Active Campaign column).
    """
    return (
        select(CampaignLead.id)
        .join(Campaign, Campaign.id == CampaignLead.campaign_id)
        .where(
            CampaignLead.person_id == Person.id,
            CampaignLead.eligibility_result == EligibilityResult.ELIGIBLE,
            Campaign.status == CampaignStatus.RUNNING,
        )
        .exists()
    )


def _lead_status_condition(status: LeadStatus, ctx: EligibilityContext) -> ColumnElement[bool]:
    """The SQL for one Lead status choice, built from the existing eligibility expressions.

    Not eligible is exactly ineligible_expression (every reason the badges and the campaign
    wizard use), so the filter and the Status column can never disagree. Eligible is "not that
    and not in a Running campaign"; a lead can match Not eligible and Running campaign together.
    """
    if status is LeadStatus.NOT_ELIGIBLE:
        return ineligible_expression(ctx)
    if status is LeadStatus.RUNNING_CAMPAIGN:
        return _in_running_campaign()
    return and_(~ineligible_expression(ctx), ~_in_running_campaign())


def _filter_conditions(filters: FilterSet, ctx: EligibilityContext) -> list[ColumnElement[bool]]:
    """Return one SQL condition per filter that is set; they are combined with AND.

    Args:
        filters: The validated search definition.
        ctx: Eligibility inputs (clock time, cooling-off days) for the default view.
    """
    conditions: list[ColumnElement[bool]] = []
    if filters.industries:
        conditions.append(_equals_any(Company.industry, filters.industries))
    if filters.company_names:
        conditions.append(_contains_any(Company.name, filters.company_names))
    if filters.size_bands:
        conditions.append(_size_band_condition(filters.size_bands))
    if filters.countries:
        conditions.append(
            _location_condition(Person.country, Company.hq_country, filters.countries)
        )
    if filters.states:
        conditions.append(_location_condition(Person.state, Company.hq_state, filters.states))
    if filters.cities:
        conditions.append(_location_condition(Person.city, Company.hq_city, filters.cities))
    if filters.titles:
        conditions.append(_contains_any(Person.title, filters.titles))
    if filters.technologies:
        # PostgreSQL array overlap (&&): any chosen tag is present; the GIN index serves it.
        conditions.append(Company.technologies.op("&&")(literal(filters.technologies, ARRAY(Text))))
    if filters.uses_salesforce is not None:
        conditions.append(Company.uses_salesforce.is_(filters.uses_salesforce))
    if filters.revenue_min is not None:
        conditions.append(Company.annual_revenue >= filters.revenue_min)
    if filters.revenue_max is not None:
        conditions.append(Company.annual_revenue <= filters.revenue_max)
    if filters.funding_stages:
        conditions.append(_equals_any(Company.latest_funding_round_type, filters.funding_stages))
    if filters.flags_include:
        conditions.append(_flag_exists(filters.flags_include))
    if filters.flags_exclude:
        conditions.append(~_flag_exists(filters.flags_exclude))
    # Default view: everyone except opted-out leads (D-106, D-067); "show opted-out" adds them.
    # "Not eligible" must list opted-out leads too, so it lifts the default hiding (T-238).
    show_opted_out = filters.show_opted_out or filters.lead_status is LeadStatus.NOT_ELIGIBLE
    if not show_opted_out:
        conditions.append(~reason_expression(EligibilityReason.OPTED_OUT, ctx))
    if filters.eligible_only:
        conditions.append(~ineligible_expression(ctx))
    if filters.lead_status is not None:
        conditions.append(_lead_status_condition(filters.lead_status, ctx))
    return conditions


def apply_filters(stmt: Select[Any], filters: FilterSet, ctx: EligibilityContext) -> Select[Any]:
    """Narrow a query over people (outer-joined to companies) by a FilterSet.

    Args:
        stmt: A select that includes Person and an outer join to Company.
        filters: The validated search definition.
        ctx: Eligibility inputs for the default view and "eligible only".

    Returns:
        The same query with every filter applied.
    """
    conditions = _filter_conditions(filters, ctx)
    if filters.import_id is not None or filters.import_outcome is not None:
        import_conditions = [RawRow.person_id == Person.id]
        if filters.import_id is not None:
            import_conditions.append(RawRow.import_file_id == filters.import_id)
        if filters.import_outcome is not None:
            outcome = "imported" if filters.import_outcome == "new" else filters.import_outcome
            import_conditions.append(RawRow.outcome == outcome)
        conditions.append(select(RawRow.id).where(*import_conditions).exists())
    return stmt.where(*conditions) if conditions else stmt


# --- Ordering ---


def order_by_terms(sort: SortField, direction: SortDirection) -> list[ColumnElement[Any]]:
    """Return the ORDER BY terms: the chosen column, empty values last, then id for stable pages."""
    text_columns: dict[SortField, list[ColumnElement[Any]]] = {
        SortField.NAME: [func.lower(Person.last_name), func.lower(Person.first_name)],
        SortField.COMPANY: [func.lower(Company.name)],
        SortField.TITLE: [func.lower(Person.title)],
        SortField.LAST_CONTACTED_AT: [Person.last_contacted_at],
        SortField.CREATED_AT: [Person.created_at],
    }
    ordered: list[ColumnElement[Any]] = []
    for column in text_columns[sort]:
        ordered.append(
            column.asc().nulls_last()
            if direction is SortDirection.ASC
            else column.desc().nulls_last()
        )
    # The id tiebreaker keeps paging stable when many leads share the same value.
    ordered.append(Person.id.asc())
    return ordered


# --- Extra facts for the rows on one page (one query each, never one per lead) ---


@dataclass(frozen=True, slots=True)
class PageFacts:
    """Per-person facts gathered for one page of results."""

    primary_emails: dict[UUID, PrimaryEmail]
    flags: dict[UUID, list[LeadStatusFlagType]]
    owners: dict[UUID, OwnerSummary]
    badges: dict[UUID, list[Badge]]
    # Live campaign per person (T-281); people without one are absent.
    active_campaigns: dict[UUID, "ActiveCampaign"]
    cooling_off_days: int
    # Lead status (T-238): every blocking reason per person (absent = eligible), the people in a
    # Running campaign, and the Running campaign each may be shown (only one the viewer can see).
    reasons: dict[UUID, list[EligibilityReason]] = field(default_factory=dict)
    in_running_campaign: frozenset[UUID] = frozenset()
    running_campaigns: dict[UUID, "RunningCampaign"] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ActiveCampaign:
    """The campaign a person is currently enrolled in."""

    id: UUID
    name: str
    target_date: date
    # Emails of this campaign already sent to the person, out of `SEQUENCE_STEP_COUNT` (T-248).
    steps_sent: int = 0
    # True when no email of the campaign is still waiting to go out although some were queued:
    # every step was either sent or ended (reply, bounce, opt-out, failure and similar).
    sequence_finished: bool = False


# The sequence is always three emails: first email, follow-up 1, follow-up 2 (D-084).
SEQUENCE_STEP_COUNT = 3
# Queue states in which a step may still be sent; every other state is final (sent, failed or
# cancelled), so a person with none of these left has nothing more coming from the campaign.
_PENDING_MESSAGE_STATUSES = (
    OutreachMessageStatus.PLANNED,
    OutreachMessageStatus.SCHEDULED,
    OutreachMessageStatus.HELD,
    OutreachMessageStatus.SENDING,
    OutreachMessageStatus.DEFERRED,
)


def _load_active_campaigns(db: Session, person_ids: Sequence[UUID]) -> dict[UUID, ActiveCampaign]:
    """Return each person's live campaign in one query (no query per lead).

    Live means enrolled as an eligible lead in a non-cancelled campaign whose target date has not
    passed, judged on core.clock.now() so the test clock moves it. A campaign without a target
    date is not tracked. With several, the one ending last is shown.

    The same query also counts each person's sent and still-pending queue rows for that campaign
    (LEFT JOIN plus GROUP BY), so the sequence progress costs no extra query per page (T-248).
    Read-only: it only reads `outreach_messages`, never writes or filters on it.
    """
    today = clock_now().date()
    rows = db.execute(
        select(
            CampaignLead.person_id,
            Campaign.id,
            Campaign.name,
            Campaign.target_completion_date,
            func.count(OutreachMessage.id)
            .filter(OutreachMessage.status == OutreachMessageStatus.SENT)
            .label("sent"),
            func.count(OutreachMessage.id)
            .filter(OutreachMessage.status.in_(_PENDING_MESSAGE_STATUSES))
            .label("pending"),
            func.count(OutreachMessage.id).label("queued"),
        )
        .join(Campaign, Campaign.id == CampaignLead.campaign_id)
        .outerjoin(
            OutreachMessage,
            and_(
                OutreachMessage.campaign_id == CampaignLead.campaign_id,
                OutreachMessage.person_id == CampaignLead.person_id,
            ),
        )
        .where(
            CampaignLead.person_id.in_(person_ids),
            CampaignLead.eligibility_result == EligibilityResult.ELIGIBLE,
            Campaign.status != CampaignStatus.CANCELLED,
            Campaign.target_completion_date.is_not(None),
            Campaign.target_completion_date >= today,
        )
        .group_by(
            CampaignLead.person_id,
            Campaign.id,
            Campaign.name,
            Campaign.target_completion_date,
        )
        .order_by(Campaign.target_completion_date, Campaign.name)
    ).all()
    # Ascending order, so the last row written per person is the latest end date.
    return {
        person_id: ActiveCampaign(
            campaign_id,
            name,
            target_date,
            steps_sent=sent,
            # Nothing queued yet means "not started", not "finished".
            sequence_finished=queued > 0 and pending == 0,
        )
        for person_id, campaign_id, name, target_date, sent, pending, queued in rows
    }


@dataclass(frozen=True, slots=True)
class RunningCampaign:
    """A Running campaign a lead belongs to, shown only to a user who may see that campaign."""

    id: UUID
    name: str


def _may_see_campaign(actor: User, owner_id: UUID, viewable: frozenset[UUID]) -> bool:
    """The campaign visibility rule (campaigns.services.can_view_campaign), unchanged.

    The owner, a manager, an admin, or a rep granted read-only view of the owner may see it.
    """
    return actor.role in (UserRole.MANAGER, UserRole.ADMIN) or owner_id in viewable


def _load_running_campaigns(
    db: Session, person_ids: Sequence[UUID], actor: User | None
) -> tuple[frozenset[UUID], dict[UUID, RunningCampaign]]:
    """Return who is in a Running campaign and which of those campaigns the viewer may name.

    One query for the page. Without an actor (export, internal callers) no name is returned. When
    a lead is in several Running campaigns the first visible one by name is shown.
    """
    rows = db.execute(
        select(CampaignLead.person_id, Campaign.id, Campaign.name, Campaign.owner_id)
        .join(Campaign, Campaign.id == CampaignLead.campaign_id)
        .where(
            CampaignLead.person_id.in_(person_ids),
            CampaignLead.eligibility_result == EligibilityResult.ELIGIBLE,
            Campaign.status == CampaignStatus.RUNNING,
        )
        .order_by(Campaign.name, Campaign.id)
    ).all()
    running = frozenset(person_id for person_id, *_ in rows)
    if actor is None:
        return running, {}
    viewable = viewable_owner_ids(actor)
    shown: dict[UUID, RunningCampaign] = {}
    for person_id, campaign_id, name, owner_id in rows:
        if person_id not in shown and _may_see_campaign(actor, owner_id, viewable):
            shown[person_id] = RunningCampaign(campaign_id, name)
    return running, shown


def _load_reasons(
    db: Session, person_ids: Sequence[UUID], ctx: EligibilityContext
) -> dict[UUID, list[EligibilityReason]]:
    """Every blocking reason of the page's people in one query, from the eligibility SQL."""
    columns = [reason_expression(reason, ctx).label(reason.value) for reason in EligibilityReason]
    rows = db.execute(select(Person.id, *columns).where(Person.id.in_(person_ids))).all()
    reasons: dict[UUID, list[EligibilityReason]] = {}
    for row in rows:
        blocking = [reason for reason in EligibilityReason if getattr(row, reason.value)]
        if blocking:  # eligible people are absent, so the row shows an empty list
            reasons[row.id] = blocking
    return reasons


def _load_badges(
    db: Session, person_ids: Sequence[UUID], ctx: EligibilityContext
) -> dict[UUID, list[Badge]]:
    """Compute every badge for the page's people in one query, using the eligibility SQL."""
    reason_columns = [
        reason_expression(reason, ctx).label(badge.value)
        for badge, reason in _BADGE_REASONS.items()
    ]
    warning_column = warning_expression(EligibilityWarning.UNVERIFIED_EMAIL, ctx).label(
        Badge.UNVERIFIED_EMAIL.value
    )
    # Shown for every open pair, also a name-plus-company one that no longer blocks contact
    # (T-354): the lead is contactable but a manager may still want to merge it.
    duplicate_column = (
        exists()
        .where(
            DuplicateCandidate.status == DuplicateStatus.OPEN,
            or_(
                DuplicateCandidate.person_a_id == Person.id,
                DuplicateCandidate.person_b_id == Person.id,
            ),
        )
        .label(Badge.POSSIBLE_DUPLICATE.value)
    )
    rows = db.execute(
        select(Person.id, *reason_columns, warning_column, duplicate_column).where(
            Person.id.in_(person_ids)
        )
    ).all()
    badges: dict[UUID, list[Badge]] = {}
    for row in rows:
        # Badge declaration order, so the list is the same for every lead.
        badges[row.id] = [badge for badge in Badge if getattr(row, badge.value)]
    return badges


def load_page_facts(
    db: Session,
    people: Sequence[Person],
    ctx: EligibilityContext,
    actor: User | None = None,
) -> PageFacts:
    """Gather primary emails, flags, owners, badges and lead status for the people on one page.

    `actor` decides which Running campaign names may be shown; without it none is shown.
    """
    ids = [person.id for person in people]
    primary_emails = {
        email.person_id: PrimaryEmail(
            address=email.address, verification_status=email.verification_status
        )
        for email in db.scalars(
            select(PersonEmail).where(
                PersonEmail.person_id.in_(ids), PersonEmail.is_primary.is_(True)
            )
        )
    }
    flags: dict[UUID, list[LeadStatusFlagType]] = {}
    for person_id, flag_type in db.execute(
        select(LeadStatusFlag.person_id, LeadStatusFlag.flag_type)
        .where(LeadStatusFlag.person_id.in_(ids))
        .order_by(LeadStatusFlag.flag_type)
    ):
        flags.setdefault(person_id, []).append(flag_type)
    owner_ids = {person.owner_id for person in people if person.owner_id is not None}
    owners = {
        user_id: OwnerSummary(id=user_id, name=email)
        for user_id, email in db.execute(select(User.id, User.email).where(User.id.in_(owner_ids)))
    }
    return PageFacts(
        primary_emails,
        flags,
        owners,
        _load_badges(db, ids, ctx),
        _load_active_campaigns(db, ids),
        ctx.cooling_off_days,
        _load_reasons(db, ids, ctx),
        *_load_running_campaigns(db, ids, actor),
    )


def to_row(person: Person, company: Company | None, facts: PageFacts) -> SearchRow:
    """Assemble one result row from the person, their company and the page facts."""
    active = facts.active_campaigns.get(person.id)
    running = facts.running_campaigns.get(person.id)
    cooling_until = cooling_off_until(person.last_contacted_at, facts.cooling_off_days)
    # Same strict comparison as the eligibility cooling-off rule; an ended window is not shown.
    cooling_now = cooling_until is not None and cooling_until > clock_now()
    return SearchRow(
        person_id=person.id,
        first_name=person.first_name,
        last_name=person.last_name,
        title=person.title,
        seniority=person.seniority,
        city=person.city,
        state=person.state,
        country=person.country,
        company=None
        if company is None
        else CompanySummary(
            id=company.id,
            name=company.name,
            industry=company.industry,
            employee_count=company.employee_count,
            hq_city=company.hq_city,
            hq_state=company.hq_state,
            hq_country=company.hq_country,
        ),
        primary_email=facts.primary_emails.get(person.id),
        owner=facts.owners.get(person.owner_id) if person.owner_id else None,
        last_contacted_at=person.last_contacted_at,
        flags=facts.flags.get(person.id, []),
        badges=facts.badges.get(person.id, []),
        active_campaign_id=active.id if active else None,
        active_campaign_name=active.name if active else None,
        active_campaign_target_date=active.target_date if active else None,
        active_campaign_steps_sent=active.steps_sent if active else None,
        active_campaign_steps_total=SEQUENCE_STEP_COUNT if active else None,
        active_campaign_sequence_finished=active.sequence_finished if active else None,
        in_cooling_period=cooling_now,
        cooling_until=cooling_until if cooling_now else None,
        ineligible_reasons=facts.reasons.get(person.id, []),
        in_running_campaign=person.id in facts.in_running_campaign,
        running_campaign_id=running.id if running else None,
        running_campaign_name=running.name if running else None,
    )


def search_leads(
    db: Session,
    filters: FilterSet,
    *,
    sort: SortField = SortField.NAME,
    direction: SortDirection = SortDirection.ASC,
    limit: int,
    offset: int,
    actor: User | None = None,
) -> SearchResponse:
    """Run one search and return a page of rows plus the total number of matches.

    Every BD user sees every lead (D-001, D-026), so no per-user scoping is applied here.
    The caller's permission is checked by the endpoint. The lead_status filter only narrows
    that result. `actor` limits which Running campaign names are shown (T-238).

    Args:
        db: Database session.
        filters: The validated search definition.
        sort: Column to order by.
        direction: Ascending or descending.
        limit: Page size (the endpoint caps it).
        offset: Rows to skip.
    """
    ctx = build_context(db)
    join = Person.company_id == Company.id
    total = db.scalar(
        apply_filters(
            select(func.count(Person.id)).select_from(Person).outerjoin(Company, join), filters, ctx
        )
    )
    page = db.execute(
        apply_filters(select(Person, Company).outerjoin(Company, join), filters, ctx)
        .order_by(*order_by_terms(sort, direction))
        .limit(limit)
        .offset(offset)
    ).all()
    facts = load_page_facts(db, [person for person, _ in page], ctx, actor) if page else None
    items = [to_row(person, company, facts) for person, company in page] if facts else []
    return SearchResponse(items=items, total=total or 0, limit=limit, offset=offset)


def search_assigned_leads(
    db: Session,
    actor: User,
    filters: FilterSet,
    *,
    status: Literal["all", "done", "pending"],
    sort: SortField = SortField.NAME,
    direction: SortDirection = SortDirection.ASC,
    limit: int,
    offset: int,
) -> AssignedSearchResponse:
    """Return a page of only the actor's current leads, optionally filtered by contact history.

    Ownership always comes from the authenticated actor, never from request data. Done means
    the person has at least one Touch, matching the existing import assignment view.

    Args:
        db: Database session.
        actor: Authenticated user whose current ownership defines the result scope.
        filters: The validated search definition.
        status: One of all, done or pending.
        sort: Column to order by.
        direction: Ascending or descending.
        limit: Page size, capped by the request schema.
        offset: Rows to skip.

    Returns:
        A page of the actor's leads and the total matching the filters.
    """
    ctx = build_context(db)
    join = Person.company_id == Company.id
    has_touch = select(Touch.id).where(Touch.person_id == Person.id).exists()
    scope_conditions: list[ColumnElement[bool]] = [Person.owner_id == actor.id]
    if status == "done":
        scope_conditions.append(has_touch)
    elif status == "pending":
        scope_conditions.append(~has_touch)

    total = db.scalar(
        apply_filters(
            select(func.count(Person.id)).select_from(Person).outerjoin(Company, join),
            filters,
            ctx,
        ).where(*scope_conditions)
    )
    page = db.execute(
        apply_filters(
            select(Person, Company, has_touch.label("done")).outerjoin(Company, join),
            filters,
            ctx,
        )
        .where(*scope_conditions)
        .order_by(*order_by_terms(sort, direction))
        .limit(limit)
        .offset(offset)
    ).all()
    people = [person for person, _, _ in page]
    facts = load_page_facts(db, people, ctx, actor) if people else None
    items = (
        [
            AssignedSearchRow(
                **to_row(person, company, facts).model_dump(),
                done=done,
            )
            for person, company, done in page
        ]
        if facts
        else []
    )
    return AssignedSearchResponse(items=items, total=total or 0, limit=limit, offset=offset)


# --- Filter checkbox values ---


def _distinct_values(db: Session, *columns: ColumnElement[Any]) -> tuple[list[str], bool]:
    """Return the distinct non-empty values of the columns, case-insensitively, and a cut flag.

    Several columns are merged (a location filter matches the person or the company). Values
    that differ only by case count once. At most MAX_FILTER_OPTIONS are returned.
    """
    merged = union_all(*(select(column.label("value")) for column in columns)).subquery()
    value = merged.c.value
    rows = db.scalars(
        select(func.min(value))
        .where(value.is_not(None), func.length(func.trim(value)) > 0)
        .group_by(func.lower(value))
        .order_by(func.lower(value))
        .limit(MAX_FILTER_OPTIONS + 1)
    ).all()
    return list(rows[:MAX_FILTER_OPTIONS]), len(rows) > MAX_FILTER_OPTIONS


def get_filter_options(db: Session) -> FilterOptionsResponse:
    """Return the values the filter checkboxes offer, read from the lead data.

    Fixed lists (size bands, flags) are always complete; the data-driven lists are capped
    and named in `truncated` when cut.
    """
    truncated: list[str] = []

    def options(name: str, *columns: ColumnElement[Any]) -> list[str]:
        values, cut = _distinct_values(db, *columns)
        if cut:
            truncated.append(name)
        return values

    return FilterOptionsResponse(
        industries=options("industries", Company.industry),
        countries=options("countries", Person.country, Company.hq_country),
        states=options("states", Person.state, Company.hq_state),
        cities=options("cities", Person.city, Company.hq_city),
        funding_stages=options("funding_stages", Company.latest_funding_round_type),
        technologies=options("technologies", func.unnest(Company.technologies)),
        size_bands=list(SizeBand),
        flags=list(LeadStatusFlagType),
        truncated=truncated,
    )
