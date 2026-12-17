"""Tests for the M5-A0 scaffold: empty routers, audit actions, permissions, contracts, task names.

Needed so the names every later M5 task builds on (the pre-mounted routers, the AuditAction
vocabulary, the three new capabilities, the contracts and the worker import path) cannot drift
or be removed unnoticed. No database is used: everything here is plain Python.
"""

import pytest
from fastapi import APIRouter

import app.main as main_module
from app.audit.services import AuditAction
from app.core import clock_api
from app.core.models import UserRole
from app.core.permissions import PERMISSION_ROLES, Permission
from app.mail import contracts as mail_contracts
from app.mail import outbox_api
from app.notifications import notifications_api
from app.outreach import contracts as outreach_contracts
from app.outreach import control_api, settings_api
from app.outreach import tasks as outreach_tasks
from app.worker import app as worker_app

M5_AUDIT_ACTIONS = {
    "CAMPAIGN_STARTED": "campaign.started",
    "CAMPAIGN_PAUSED": "campaign.paused",
    "CAMPAIGN_RESUMED": "campaign.resumed",
    "SETTINGS_SENDING_LIMITS_UPDATED": "settings.sending_limits_updated",
    "MAILBOX_CREATED": "mailbox.created",
    "MAILBOX_UPDATED": "mailbox.updated",
    "TEST_RECIPIENTS_UPDATED": "test_recipients.updated",
    "CLOCK_OFFSET_CHANGED": "clock.offset_changed",
    "EXPORT_CAMPAIGN_RESULTS_DOWNLOADED": "export.campaign_results_downloaded",
}

# (router module, expected prefix, expected tag, name main.py imports it under)
ROUTERS = [
    (control_api, "/campaigns", "campaign-control", "campaign_control_router"),
    (settings_api, "/sending", "sending-settings", "sending_settings_router"),
    (outbox_api, "/outbox", "outbox", "outbox_router"),
    (clock_api, "/test-clock", "test-clock", "test_clock_router"),
    (notifications_api, "/notifications", "notifications", "notifications_router"),
]

# Routers whose endpoints are built; a router leaves the "still empty" check when its task lands
# (settings_api: M5-A1, clock_api: M5-A2, control_api: M5-A4, outbox_api: M5-A6,
# notifications_api: M5-A10).
ROUTERS_WITH_ENDPOINTS: set[object] = {
    settings_api,  # M5-A1 /sending
    clock_api,  # M5-A2 /test-clock
    control_api,  # M5-A4 /campaigns start, pause, resume, estimate
    outbox_api,  # M5-A6 /outbox list and detail
    notifications_api,  # M5-A10 /notifications dashboard and bell
}


@pytest.mark.parametrize(("module", "prefix", "tag", "main_name"), ROUTERS)
def test_m5_router_is_empty_prefixed_and_mounted(
    module: object, prefix: str, tag: str, main_name: str
) -> None:
    """Each M5 router has its prefix and tag and is imported by main.py; unbuilt ones are empty."""
    router = module.router  # type: ignore[attr-defined]
    assert isinstance(router, APIRouter)
    assert router.prefix == prefix
    assert router.tags == [tag]
    if module not in ROUTERS_WITH_ENDPOINTS:
        assert router.routes == []
    assert getattr(main_module, main_name) is router


def test_m5_audit_actions_exist_with_agreed_values() -> None:
    """All nine M5 audit actions exist with area.event values, and no value is duplicated."""
    for member, value in M5_AUDIT_ACTIONS.items():
        assert AuditAction[member].value == value
    values = [action.value for action in AuditAction]
    assert len(values) == len(set(values))


def test_operate_campaign_is_rep_only() -> None:
    """OPERATE_CAMPAIGN is granted to reps only (Q-ROLES-03); U21 may widen it later."""
    assert PERMISSION_ROLES[Permission.OPERATE_CAMPAIGN] == frozenset({UserRole.REP})


@pytest.mark.parametrize("permission", [Permission.VIEW_OUTBOX, Permission.VIEW_DASHBOARD])
def test_outbox_and_dashboard_views_are_open_to_every_role(permission: Permission) -> None:
    """VIEW_OUTBOX and VIEW_DASHBOARD are granted to all roles; scoping is object-level."""
    assert PERMISSION_ROLES[permission] == frozenset(UserRole)


def test_m5_task_names_are_the_agreed_ones() -> None:
    """The three job names are fixed seam names used by the scheduler and the send pipeline."""
    assert outreach_tasks.SCHEDULER_TICK_TASK_NAME == "outreach.scheduler_tick"
    assert outreach_tasks.SEND_MESSAGE_TASK_NAME == "outreach.send_message"
    assert outreach_tasks.RECOVER_STUCK_TASK_NAME == "outreach.recover_stuck"


def test_worker_lists_the_outreach_task_module() -> None:
    """The worker imports app.outreach.tasks so its jobs get registered once they exist."""
    assert "app.outreach.tasks" in worker_app.import_paths


def test_defer_reasons_and_outcomes_have_the_agreed_values() -> None:
    """DeferReason and SendOutcome hold exactly the agreed machine-readable values."""
    assert {r.value for r in outreach_contracts.DeferReason} == {
        "daily_cap",
        "hourly_cap",
        "company_cap",
        "contact_limit",
        "min_gap",
        "outside_window",
        "mailbox_not_approved",  # added by M7-B2 (mailbox approval gate)
    }
    assert {o.value for o in outreach_contracts.SendOutcome} == {
        "sent",
        "deferred",
        "cancelled",
        "retry_scheduled",
        "failed",
    }


def test_sender_protocol_has_send_and_reply_in_thread() -> None:
    """The Sender Protocol declares exactly send() and reply_in_thread() (m5.md M5-A0)."""
    members = {name for name in vars(mail_contracts.Sender) if not name.startswith("_")}
    assert members == {"send", "reply_in_thread"}


def test_rendered_email_and_send_result_are_frozen() -> None:
    """RenderedEmail and SendResult are immutable dataclasses, so a sender cannot alter them."""
    assert mail_contracts.RenderedEmail.__dataclass_params__.frozen  # type: ignore[attr-defined]
    assert mail_contracts.SendResult.__dataclass_params__.frozen  # type: ignore[attr-defined]
