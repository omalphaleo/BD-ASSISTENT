"""Per-campaign sending-settings overrides and the effective settings of a campaign (T-358).

Needed so a rep can ask for custom limits, sending window and follow-up cadence for one campaign
while an admin keeps control: the override is stored on the campaign, takes effect only after an
admin approves it, and blocks launching until then. Drafting and review are never blocked by a
pending override. planning, start_slots, the scheduler, the send-time recheck and the estimate
all call get_effective_campaign_settings(), so there is exactly one place that merges the global
settings with an approved override. Opt-outs, erasure suppression, the contact limit, the minimum
gap, the cooling-off period and the real-sending gate are NOT overridable (see OVERRIDE_FIELDS),
so a campaign can never relax a compliance rule.
"""

import dataclasses
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.campaigns.models import Campaign, CampaignStatus, SettingOverrideStatus
from app.campaigns.services import CampaignNotFoundError, can_view_campaign
from app.campaigns.setting_override import (
    MAX_OVERRIDE_REASON_LENGTH,
    InvalidCustomSettingsError,
    cumulative_day_offsets,
    parse_sequence_day_gaps,
    register_override_applier,
)
from app.core.clock import now
from app.core.models import User
from app.core.permissions import Permission, PermissionDeniedError, has_permission, is_owner
from app.notifications.services import (
    notify_setting_override_decided,
    notify_setting_override_requested,
)
from app.outreach.settings import (
    SendingLimits,
    SettingsValidationError,
    _validate,  # the same range and window rules the admin's global form uses
    read_sending_limits,
)

# Rep-facing key of a custom setting -> the SendingLimits field it replaces. Only these seven can
# be overridden (the per-contact limit joined them in T-365, still behind Admin approval);
# everything else (minimum gap, cooling-off, opt-outs, the sending gate) stays global on purpose.
OVERRIDE_FIELDS: Final[dict[str, str]] = {
    "max_per_day": "mailbox_daily_cap",
    "max_per_hour": "mailbox_hourly_cap",
    "max_people_per_company_per_day": "company_daily_cap",
    "send_window_start": "window_start",
    "send_window_end": "window_end",
    "max_emails_per_contact_30d": "person_contact_limit",
    "sequence_day_gaps": "sequence_day_gaps",
}
# An override can be set or reverted until the campaign is launched.
EDITABLE_STATUSES: Final = (
    CampaignStatus.DRAFT,
    CampaignStatus.GENERATING,
    CampaignStatus.AWAITING_REVIEW,
    CampaignStatus.WAITING_FOR_APPROVAL,
    CampaignStatus.APPROVED,
)
BLOCKING_STATUSES: Final = (SettingOverrideStatus.PENDING_APPROVAL, SettingOverrideStatus.REJECTED)
AUDIT_OBJECT_TYPE: Final = "campaign"
WINDOW_HOURS_DIVISOR: Final = 60  # minutes per hour


class SettingOverrideStateError(Exception):
    """The override cannot change now (campaign already launched, or nothing is pending)."""


class SettingOverrideBlockedError(Exception):
    """Launch refused: the campaign's custom settings are pending approval or were rejected."""


@dataclass(frozen=True, slots=True)
class SettingOverrideView:
    """What the Campaign Detail screen shows: global values beside the requested override.

    Attributes:
        status: None (global settings), pending_approval, approved or rejected.
        global_settings: The current global values under the rep-facing keys.
        custom_settings: The requested values (same keys), or None without an override.
        global_day_offsets / custom_day_offsets: Days from launch of each step, e.g. [0, 3, 10].
        warnings: Fixed codes for requested values that conflict (shown to the admin).
    """

    status: SettingOverrideStatus | None
    global_settings: dict[str, object]
    custom_settings: dict[str, object] | None
    global_day_offsets: list[int]
    custom_day_offsets: list[int] | None
    min_gap_business_days: int
    person_contact_limit: int
    reason: str | None
    reviewed_by_id: uuid.UUID | None
    reviewed_at: datetime | None
    review_note: str | None
    warnings: list[str]


# --- Effective settings (the single merge point) ---


def _global_values(limits: SendingLimits) -> dict[str, object]:
    """The global limits under the rep-facing override keys."""
    return {key: getattr(limits, field) for key, field in OVERRIDE_FIELDS.items()}


def merge_campaign_settings(limits: SendingLimits, campaign: Campaign) -> SendingLimits:
    """The limits a campaign runs under: global, plus its override only when approved.

    A pending or rejected override is ignored, so a rep can never send under limits an admin has
    not approved. Only OVERRIDE_FIELDS are read, so no other limit can be changed from here.
    """
    custom = campaign.custom_settings_json
    if campaign.setting_override_status is not SettingOverrideStatus.APPROVED or not custom:
        return limits
    changes = {field: custom[key] for key, field in OVERRIDE_FIELDS.items() if key in custom}
    return dataclasses.replace(limits, **changes)  # type: ignore[arg-type]


def get_effective_campaign_settings(db: Session, campaign: Campaign) -> SendingLimits:
    """The effective sending settings of one campaign (single source of truth, T-358).

    Used by get_available_start_slots(), estimate_campaign(), plan_messages(), the scheduler and
    enforce_limits(); the global settings are read fresh so an admin's change still applies to
    every setting the campaign does not override.
    """
    return merge_campaign_settings(read_sending_limits(db), campaign)


def effective_limits_by_campaign(
    db: Session, campaign_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, SendingLimits]:
    """Effective settings per campaign id, reading the global settings once (scheduler batches)."""
    limits = read_sending_limits(db)
    campaigns = db.scalars(select(Campaign).where(Campaign.id.in_(list(campaign_ids))))
    return {campaign.id: merge_campaign_settings(limits, campaign) for campaign in campaigns}


def assert_launchable(campaign: Campaign) -> None:
    """Block launching while custom settings await approval or were rejected (T-358).

    Raises:
        SettingOverrideBlockedError: the override status is pending_approval or rejected.
    """
    if campaign.setting_override_status in BLOCKING_STATUSES:
        raise SettingOverrideBlockedError


# --- Validation ---


def normalise_custom_settings(
    limits: SendingLimits, custom_settings: Mapping[str, object]
) -> dict[str, object]:
    """Merge a rep's submitted values over the global ones and validate the whole set.

    Missing keys take the current global value, so the stored override is a complete snapshot
    of what the admin reviewed.

    Raises:
        SettingsValidationError: an unknown key, or a value breaks a range, window or cadence rule.
    """
    unknown = set(custom_settings) - set(OVERRIDE_FIELDS)
    if unknown:
        raise SettingsValidationError(["custom_settings holds a setting that cannot be changed"])
    merged = {**_global_values(limits), **custom_settings}
    # Run the global form's own validation on a complete value set so the rules never drift.
    candidate = {**dataclasses.asdict(limits)}
    candidate.update({field: merged[key] for key, field in OVERRIDE_FIELDS.items()})
    # The contact limit and minimum gap in `candidate` are the Admin's global ones (T-364).
    # The wording names the Admin only while the contact limit is still the global one (T-365).
    field_errors = _validate(
        candidate, global_limits=candidate["person_contact_limit"] == limits.person_contact_limit
    )
    # Only the six overridable fields can be edited here, so report errors under the rep-facing
    # keys. An error on a global-only field (e.g. a stored value now out of range) has no input
    # to mark and stays in the general problem list.
    by_override_key = {field: key for key, field in OVERRIDE_FIELDS.items()}
    keyed = {by_override_key[f]: m for f, m in field_errors.items() if f in by_override_key}
    if field_errors:
        raise SettingsValidationError(list(field_errors.values()), keyed)
    return merged


def _conflict_warnings(values: Mapping[str, object]) -> list[str]:
    """Fixed warning codes for values that contradict each other (shown beside the override)."""
    start = str(values["send_window_start"]).split(":")
    end = str(values["send_window_end"]).split(":")
    window_minutes = (int(end[0]) * 60 + int(end[1])) - (int(start[0]) * 60 + int(start[1]))
    hourly_capacity = int(values["max_per_hour"]) * window_minutes // WINDOW_HOURS_DIVISOR  # type: ignore[call-overload]
    warnings = []
    if hourly_capacity < int(values["max_per_day"]):  # type: ignore[call-overload]
        warnings.append("daily_cap_unreachable_with_hourly_cap_and_window")
    return warnings


# --- Reads ---


def _view(campaign: Campaign, limits: SendingLimits) -> SettingOverrideView:
    """Build the comparison view for one campaign."""
    custom = campaign.custom_settings_json
    global_values = _global_values(limits)
    return SettingOverrideView(
        status=campaign.setting_override_status,
        global_settings=global_values,
        custom_settings=dict(custom) if custom else None,
        global_day_offsets=cumulative_day_offsets(
            parse_sequence_day_gaps(str(global_values["sequence_day_gaps"]))
        ),
        custom_day_offsets=(
            cumulative_day_offsets(parse_sequence_day_gaps(str(custom["sequence_day_gaps"])))
            if custom
            else None
        ),
        min_gap_business_days=limits.min_gap_business_days,
        person_contact_limit=limits.person_contact_limit,
        reason=campaign.setting_override_reason,
        reviewed_by_id=campaign.setting_reviewed_by_id,
        reviewed_at=campaign.setting_reviewed_at,
        review_note=campaign.setting_review_note,
        warnings=_conflict_warnings(custom) if custom else [],
    )


def get_global_defaults(db: Session) -> tuple[dict[str, object], list[int]]:
    """The global values under the rep-facing keys, plus the cadence as days from launch.

    Lets the Create Campaign screen prefill the "customize settings" card before any campaign
    exists. Read-only; the route enforces the rep permission.
    """
    values = _global_values(read_sending_limits(db))
    offsets = cumulative_day_offsets(parse_sequence_day_gaps(str(values["sequence_day_gaps"])))
    return values, offsets


def get_override_view(db: Session, actor: User, campaign_id: uuid.UUID) -> SettingOverrideView:
    """The global settings next to the campaign's override, for anyone who may see the campaign.

    Raises:
        CampaignNotFoundError: no such campaign, or it is another rep's.
    """
    campaign = db.get(Campaign, campaign_id)
    if campaign is None or not can_view_campaign(actor, campaign):
        raise CampaignNotFoundError
    return _view(campaign, read_sending_limits(db))


# --- Writes ---


def _require(actor: User, permission: Permission) -> None:
    """Re-check a capability inside the service (a hidden button is not access control).

    Raises:
        PermissionDeniedError: the actor's role does not grant the capability.
    """
    if not has_permission(actor, permission):
        raise PermissionDeniedError


def _load_owned_editable(db: Session, actor: User, campaign_id: uuid.UUID) -> Campaign:
    """Lock and return the actor's own campaign if its override may still change.

    Raises:
        PermissionDeniedError: not a rep (managers and admins are read-only here).
        CampaignNotFoundError: no such campaign, or it is another rep's.
        SettingOverrideStateError: the campaign was already launched or ended.
    """
    _require(actor, Permission.CREATE_CAMPAIGN)
    campaign = db.get(Campaign, campaign_id, with_for_update=True)
    if campaign is None or not is_owner(actor, campaign.owner_id):
        raise CampaignNotFoundError
    if campaign.status not in EDITABLE_STATUSES:
        raise SettingOverrideStateError
    return campaign


def _clean_reason(reason: str | None) -> str | None:
    """Trim the rep's note; blank becomes None.

    Raises:
        SettingsValidationError: the note is longer than the allowed length.
    """
    text = (reason or "").strip()
    if len(text) > MAX_OVERRIDE_REASON_LENGTH:
        raise SettingsValidationError(
            [f"the reason must not exceed {MAX_OVERRIDE_REASON_LENGTH} characters"]
        )
    return text or None


def _store_request(
    db: Session,
    actor: User,
    campaign: Campaign,
    merged: Mapping[str, object],
    reason: str | None,
    limits: SendingLimits,
    ip_address: str | None,
) -> None:
    """Save the override as pending, clear any earlier review, audit it and alert the admins."""
    campaign.custom_settings_json = dict(merged)
    campaign.setting_override_status = SettingOverrideStatus.PENDING_APPROVAL
    campaign.setting_override_reason = reason
    campaign.setting_reviewed_by_id = None
    campaign.setting_reviewed_at = None
    campaign.setting_review_note = None
    global_values = _global_values(limits)
    record(
        db,
        action=AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_REQUESTED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(campaign.id),
        summary={
            "changed_keys": sorted(k for k, v in merged.items() if v != global_values[k]),
            # "Maximum emails to one contact in 30 days: before -> after" for the audit diff
            # (T-365). Limits and schedule only, never lead data.
            "changes": {
                k: {"before": global_values[k], "after": v}
                for k, v in merged.items()
                if v != global_values[k]
            },
            "has_reason": reason is not None,
        },
        ip_address=ip_address,
    )
    notify_setting_override_requested(db, campaign)


def _clear(db: Session, actor: User, campaign: Campaign, ip_address: str | None) -> None:
    """Remove the override (whatever its status) and audit it; the campaign uses global settings."""
    campaign.custom_settings_json = None
    campaign.setting_override_status = None
    campaign.setting_override_reason = None
    campaign.setting_reviewed_by_id = None
    campaign.setting_reviewed_at = None
    campaign.setting_review_note = None
    record(
        db,
        action=AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_CLEARED,
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(campaign.id),
        summary={},
        ip_address=ip_address,
    )


def apply_override_at_creation(
    db: Session,
    actor: User,
    campaign: Campaign,
    custom_settings: Mapping[str, object],
    reason: str | None,
) -> None:
    """Store custom settings on a campaign that was just created (the caller commits).

    Values equal to the global ones mean no override: the campaign stays on defaults and needs
    no approval. Registered with campaigns.setting_override so campaign creation can call it.

    Raises:
        InvalidCustomSettingsError: a value is out of range or the cadence is malformed.
    """
    limits = read_sending_limits(db)
    try:
        merged = normalise_custom_settings(limits, custom_settings)
        cleaned_reason = _clean_reason(reason)
    except SettingsValidationError as error:
        # campaigns cannot import outreach errors, so hand it its own error type.
        raise InvalidCustomSettingsError(error.problems, error.field_errors) from error
    if merged == _global_values(limits):
        return
    # The campaign.created audit event of the caller is separate; this adds the request event.
    _store_request(db, actor, campaign, merged, cleaned_reason, limits, None)


register_override_applier(apply_override_at_creation)


def set_override(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    custom_settings: Mapping[str, object],
    reason: str | None,
    *,
    ip_address: str | None = None,
) -> SettingOverrideView:
    """Create or replace the campaign's override (owner rep, before launch) and ask the admins.

    Also the "Re-request approval" action after a rejection. Values equal to the global ones
    revert the campaign to defaults. Drafting and review are not affected.

    Raises:
        PermissionDeniedError: not a rep.
        CampaignNotFoundError: no such campaign, or it is another rep's.
        SettingOverrideStateError: the campaign was already launched or ended.
        SettingsValidationError: a value is out of range or the cadence is malformed.
    """
    campaign = _load_owned_editable(db, actor, campaign_id)
    limits = read_sending_limits(db)
    merged = normalise_custom_settings(limits, custom_settings)
    if merged == _global_values(limits):
        if campaign.setting_override_status is not None:
            _clear(db, actor, campaign, ip_address)
    else:
        _store_request(db, actor, campaign, merged, _clean_reason(reason), limits, ip_address)
    db.commit()
    return _view(campaign, limits)


def clear_override(
    db: Session, actor: User, campaign_id: uuid.UUID, *, ip_address: str | None = None
) -> SettingOverrideView:
    """Revert the campaign to the global settings (owner rep, before launch). Idempotent.

    Raises:
        PermissionDeniedError: not a rep.
        CampaignNotFoundError: no such campaign, or it is another rep's.
        SettingOverrideStateError: the campaign was already launched or ended.
    """
    campaign = _load_owned_editable(db, actor, campaign_id)
    if campaign.setting_override_status is not None:
        _clear(db, actor, campaign, ip_address)
    db.commit()
    return _view(campaign, read_sending_limits(db))


def _decide(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    *,
    approve: bool,
    note: str | None,
    ip_address: str | None,
    custom_settings: Mapping[str, object] | None = None,
) -> SettingOverrideView:
    """Record an admin's decision on a pending override.

    When approving, `custom_settings` replaces the rep's requested values (merged over them and
    validated with the same rules as the rep's request), so an admin can correct a request and
    approve the corrected version in one step. It is ignored for a rejection.

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        SettingOverrideStateError: no override is waiting for a decision.
        SettingsValidationError: a rejection has no note, or the admin's values are invalid.
    """
    _require(actor, Permission.REVIEW_SETTING_OVERRIDE)
    cleaned_note = (note or "").strip() or None
    if not approve and cleaned_note is None:
        raise SettingsValidationError(["a rejection needs a note for the rep"])
    if cleaned_note is not None and len(cleaned_note) > MAX_OVERRIDE_REASON_LENGTH:
        raise SettingsValidationError(
            [f"the note must not exceed {MAX_OVERRIDE_REASON_LENGTH} characters"]
        )
    campaign = db.get(Campaign, campaign_id, with_for_update=True)
    if campaign is None:
        raise CampaignNotFoundError
    if campaign.setting_override_status is not SettingOverrideStatus.PENDING_APPROVAL:
        raise SettingOverrideStateError
    admin_changed_keys: list[str] = []
    if approve and custom_settings is not None:
        # Start from what the rep asked for, so keys the admin left out keep the request.
        limits = read_sending_limits(db)
        requested = {**_global_values(limits), **(campaign.custom_settings_json or {})}
        merged = normalise_custom_settings(limits, {**requested, **custom_settings})
        admin_changed_keys = sorted(k for k, v in merged.items() if v != requested.get(k))
        campaign.custom_settings_json = merged
    campaign.setting_override_status = (
        SettingOverrideStatus.APPROVED if approve else SettingOverrideStatus.REJECTED
    )
    campaign.setting_reviewed_by_id = actor.id
    campaign.setting_reviewed_at = now()
    campaign.setting_review_note = cleaned_note
    record(
        db,
        action=(
            AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_APPROVED
            if approve
            else AuditAction.CAMPAIGN_SETTINGS_OVERRIDE_REJECTED
        ),
        actor_user_id=actor.id,
        object_type=AUDIT_OBJECT_TYPE,
        object_id=str(campaign.id),
        summary={
            "has_note": cleaned_note is not None,
            "admin_changed_keys": admin_changed_keys,
            "applied": dict(campaign.custom_settings_json or {}) if approve else None,
        },
        ip_address=ip_address,
    )
    notify_setting_override_decided(db, campaign, approved=approve)
    db.commit()
    return _view(campaign, read_sending_limits(db))


def approve_override(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    note: str | None = None,
    *,
    custom_settings: Mapping[str, object] | None = None,
    ip_address: str | None = None,
) -> SettingOverrideView:
    """Approve a pending override (admin only); from now on the campaign runs under it.

    `custom_settings` lets the admin approve a corrected version of the rep's request.

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        SettingOverrideStateError: no override is waiting for a decision.
        SettingsValidationError: the admin's corrected values are invalid.
    """
    return _decide(
        db,
        actor,
        campaign_id,
        approve=True,
        note=note,
        ip_address=ip_address,
        custom_settings=custom_settings,
    )


def reject_override(
    db: Session,
    actor: User,
    campaign_id: uuid.UUID,
    note: str,
    *,
    ip_address: str | None = None,
) -> SettingOverrideView:
    """Reject a pending override (admin only, a note is required); launching stays blocked.

    Raises:
        PermissionDeniedError: not an admin.
        CampaignNotFoundError: no such campaign.
        SettingOverrideStateError: no override is waiting for a decision.
        SettingsValidationError: the note is blank.
    """
    return _decide(db, actor, campaign_id, approve=False, note=note, ip_address=ip_address)
