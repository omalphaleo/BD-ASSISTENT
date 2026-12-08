"""Tests for the M4-0 scaffold: empty routers, audit actions, permissions and worker paths.

Needed so the names both M4 workstreams build on (the pre-mounted routers, the AuditAction
vocabulary, the two new capabilities, the task names and the worker import paths) cannot drift or
be removed unnoticed. No database is used: everything here is plain Python.
"""

import pytest
from fastapi import APIRouter

import app.main as main_module
from app.ai import tasks as ai_tasks
from app.audit.services import AuditAction
from app.campaigns import api as campaigns_api
from app.campaigns import review_api
from app.campaigns import tasks as campaign_tasks
from app.content import config_api, knowledge_api
from app.core.models import UserRole
from app.core.permissions import PERMISSION_ROLES, Permission
from app.worker import app as worker_app

M4_AUDIT_ACTIONS = {
    "KB_ITEM_CREATED": "kb_item.created",
    "KB_ITEM_UPDATED": "kb_item.updated",
    "KB_ITEM_APPROVED": "kb_item.approved",
    "KB_ITEM_RETIRED": "kb_item.retired",
    "CONTENT_CONFIG_UPDATED": "content_config.updated",
    "CONTENT_CONFIG_RESTORED": "content_config.restored",
    "CAMPAIGN_CREATED": "campaign.created",
    "SEQUENCE_EDITED": "sequence.edited",
    "SEQUENCE_REGENERATED": "sequence.regenerated",
    "CHECK_IGNORED": "sequence.check_ignored",
    "CHECK_RESTORED": "sequence.check_restored",
    "SEQUENCE_APPROVED": "sequence.approved",
    "SEQUENCE_REJECTED": "sequence.rejected",
    "SEQUENCE_REJECTION_UNDONE": "sequence.rejection_undone",
    "SEQUENCE_APPROVAL_UNDONE": "sequence.approval_undone",
    "SEQUENCE_BULK_APPROVED": "sequence.bulk_approved",
}

# (router module, expected prefix, expected tag, name main.py imports it under)
ROUTERS = [
    (knowledge_api, "/knowledge-items", "knowledge-items", "knowledge_router"),
    (config_api, "/content", "content", "content_config_router"),
    (campaigns_api, "/campaigns", "campaigns", "campaigns_router"),
    (review_api, "/sequences", "sequences", "sequences_router"),
]

# Routers whose endpoints are built; a router leaves the "still empty" check when its task lands
# (knowledge_api: M4-A1, config_api: M4-A2, campaigns_api: M4-B1, review_api: M4-B4).

ROUTERS_WITH_ENDPOINTS: set[object] = {
    knowledge_api,
    config_api,
    campaigns_api,
    review_api,
}  # M4-A1, A2, B1, B4


@pytest.mark.parametrize(("module", "prefix", "tag", "main_name"), ROUTERS)
def test_m4_router_is_empty_prefixed_and_mounted(
    module: object, prefix: str, tag: str, main_name: str
) -> None:
    """Each M4 router has its prefix and tag and is imported by main.py; unbuilt ones are empty."""
    router = module.router  # type: ignore[attr-defined]
    assert isinstance(router, APIRouter)
    assert router.prefix == prefix
    assert router.tags == [tag]
    if module not in ROUTERS_WITH_ENDPOINTS:
        assert router.routes == []
    assert getattr(main_module, main_name) is router


def test_m4_audit_actions_exist_with_agreed_values() -> None:
    """All 13 M4 audit actions exist with area.event values, and no value is duplicated."""
    for member, value in M4_AUDIT_ACTIONS.items():
        assert AuditAction[member].value == value
    values = [action.value for action in AuditAction]
    assert len(values) == len(set(values))


def test_create_campaign_is_rep_only() -> None:
    """CREATE_CAMPAIGN is granted to reps only (Q-ROLES-03); U21 may widen it later."""
    assert PERMISSION_ROLES[Permission.CREATE_CAMPAIGN] == frozenset({UserRole.REP})


def test_view_campaigns_is_granted_to_every_role() -> None:
    """VIEW_CAMPAIGNS is open to rep, manager and admin; the rep-sees-own rule is object-level."""
    assert PERMISSION_ROLES[Permission.VIEW_CAMPAIGNS] == frozenset(UserRole)


def test_m4_task_names_are_the_agreed_ones() -> None:
    """The two job names are fixed seam names; content queues the embedding job by its name."""
    assert ai_tasks.GENERATE_EMBEDDING_TASK_NAME == "ai.generate_embedding"
    assert campaign_tasks.DRAFT_SEQUENCE_TASK_NAME == "campaigns.draft_sequence"


def test_worker_lists_the_two_m4_task_modules() -> None:
    """The worker imports app.ai.tasks and app.campaigns.tasks so their tasks get registered."""
    assert "app.ai.tasks" in worker_app.import_paths
    assert "app.campaigns.tasks" in worker_app.import_paths
