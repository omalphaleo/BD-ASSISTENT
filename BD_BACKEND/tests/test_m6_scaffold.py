"""Tests for the M6-A0 scaffold: routers, audit actions, permissions, contracts, task names.

Needed so the names both M6 developers build on (the pre-mounted empty routers, the new audit
actions, the four reply permissions, the frozen reply contracts and the worker import paths)
cannot drift or be removed unnoticed. No database is used: everything here is plain Python.
"""

import dataclasses

import pytest
from fastapi import APIRouter

import app.main as main_module
from app.audit.services import AuditAction
from app.core.models import UserRole
from app.core.permissions import PERMISSION_ROLES, Permission
from app.mail import replies_api
from app.mail import reply_contracts as contracts
from app.mail import tasks as mail_tasks
from app.notifications import reply_settings_api, reply_tasks, sla_tasks
from app.worker import app as worker_app

M6_AUDIT_ACTIONS = {
    "REPLY_HANDLED": "reply.handled",
    "REPLY_RELABELED": "reply.relabeled",
    "REPLY_SIMULATED": "reply.simulated",
    "REPLY_SEQUENCE_STOPPED": "reply.sequence_stopped",
    "SETTINGS_REPLY_UPDATED": "settings.reply_updated",
}

# (router module, expected prefix, expected tag, name main.py imports it under, has routes yet)
# The replies router was filled by M6-A7 and the reply-settings router by M6-B5.
ROUTERS = [
    (replies_api, "/replies", "replies", "replies_router", True),
    (reply_settings_api, "/admin/reply-settings", "reply-settings", "reply_settings_router", True),
]


@pytest.mark.parametrize(("module", "prefix", "tag", "main_name", "has_routes"), ROUTERS)
def test_m6_router_is_prefixed_and_mounted(
    module: object, prefix: str, tag: str, main_name: str, has_routes: bool
) -> None:
    """Each M6 router has its prefix and tag, is imported by main.py and is filled or empty."""
    router = module.router  # type: ignore[attr-defined]
    assert isinstance(router, APIRouter)
    assert router.prefix == prefix
    assert router.tags == [tag]
    assert bool(router.routes) is has_routes
    assert getattr(main_module, main_name) is router


def test_m6_audit_actions_exist_with_agreed_values() -> None:
    """The five M6 audit actions exist with area.event values, and no value is duplicated."""
    for member, value in M6_AUDIT_ACTIONS.items():
        assert AuditAction[member].value == value
    values = [action.value for action in AuditAction]
    assert len(values) == len(set(values))


def test_reply_permissions_have_the_agreed_roles() -> None:
    """VIEW_REPLIES all roles, HANDLE_REPLY rep only, simulate and settings admin only."""
    assert PERMISSION_ROLES[Permission.VIEW_REPLIES] == frozenset(UserRole)
    assert PERMISSION_ROLES[Permission.HANDLE_REPLY] == frozenset({UserRole.REP})
    assert PERMISSION_ROLES[Permission.SIMULATE_REPLY] == frozenset({UserRole.ADMIN})
    assert PERMISSION_ROLES[Permission.MANAGE_REPLY_SETTINGS] == frozenset({UserRole.ADMIN})


def test_m6_task_names_are_the_agreed_ones() -> None:
    """The job names are fixed seam names: mail queues the notify job by name (no import)."""
    assert mail_tasks.POLL_MAILBOXES_TASK_NAME == "mail.poll_mailboxes"
    assert mail_tasks.TRIAGE_INBOUND_TASK_NAME == "mail.triage_inbound"
    assert sla_tasks.SLA_REMINDERS_TASK_NAME == "notifications.sla_reminders"
    assert contracts.NOTIFY_REPLY_TASK_NAME == "notifications.notify_reply"
    assert reply_tasks.NOTIFY_REPLY_TASK_NAME == contracts.NOTIFY_REPLY_TASK_NAME


def test_worker_lists_the_m6_task_modules() -> None:
    """The worker imports the three M6 task modules so their jobs register once they exist."""
    for path in ("app.mail.tasks", "app.notifications.reply_tasks", "app.notifications.sla_tasks"):
        assert path in worker_app.import_paths


def test_reply_threshold_key_and_default_are_the_agreed_ones() -> None:
    """The confidence threshold lives under replies.confidence_threshold and defaults to 0.7."""
    assert contracts.REPLY_CONFIDENCE_THRESHOLD_KEY == "replies.confidence_threshold"
    assert str(contracts.DEFAULT_REPLY_CONFIDENCE_THRESHOLD) == "0.7"


def test_inbound_candidate_and_reply_outcome_are_frozen() -> None:
    """InboundCandidate and ReplyOutcome are immutable, so the pipeline cannot alter a candidate."""
    assert contracts.InboundCandidate.__dataclass_params__.frozen  # type: ignore[attr-defined]
    assert contracts.ReplyOutcome.__dataclass_params__.frozen  # type: ignore[attr-defined]


def test_reply_outcome_defaults_mean_nothing_happened() -> None:
    """A bare outcome stops no sequence, opts nobody out and asks nothing of the rep."""
    outcome = contracts.ReplyOutcome(inbound_message_id=None, category=None, method=None)
    assert dataclasses.asdict(outcome) == {
        "inbound_message_id": None,
        "category": None,
        "method": None,
        "stopped_sequence": False,
        "opted_out": False,
        "bounce": None,
        "needs_rep_attention": False,
    }


def test_mail_source_protocol_has_only_poll() -> None:
    """The MailSource Protocol declares exactly poll(), so a Graph source needs nothing more."""
    members = {name for name in vars(contracts.MailSource) if not name.startswith("_")}
    assert members == {"poll"}
