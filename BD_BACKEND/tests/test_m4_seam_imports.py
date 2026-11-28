"""Tests for the engine contract in app/ai/contracts.py and its one allowed import (M4-0).

Needed because the contract is the only thing the two M4 lanes share: the privacy rule must hold
by construction (no contact field on LeadFacts), the mirrored enums must equal the campaigns
enums they stand in for (ai cannot import campaigns), the stub engine must refuse to run, and
only campaigns/wiring.py may import the real engine. No database is used.
"""

import ast
import dataclasses
import typing
from pathlib import Path

import pytest

from app.ai import contracts
from app.campaigns import models as campaign_models
from app.campaigns.wiring import get_drafting_engine

APP_DIR = Path(__file__).resolve().parent.parent / "app"
FORBIDDEN_FIELD_PARTS = ("email", "phone", "linkedin", "url", "mobile")


def test_lead_facts_has_no_contact_detail_field() -> None:
    """No LeadFacts field name hints at an email, phone or LinkedIn value (plan section 9)."""
    names = [field.name for field in dataclasses.fields(contracts.LeadFacts)]
    offenders = [n for n in names if any(part in n for part in FORBIDDEN_FIELD_PARTS)]
    assert not offenders, offenders


def test_lead_facts_has_the_agreed_fields() -> None:
    """LeadFacts carries exactly the ten fields of m4.md section 18.2, nothing else."""
    assert [f.name for f in dataclasses.fields(contracts.LeadFacts)] == [
        "first_name",
        "job_title",
        "seniority",
        "department",
        "location",
        "company_name",
        "industry",
        "employee_count",
        "technologies",
        "funding_stage",
    ]


def test_mirrored_check_enum_equals_the_campaigns_enum() -> None:
    """contracts.ValidatorCheck has the same members and values as campaigns.ValidatorCheck."""
    mirror = {m.name: m.value for m in contracts.ValidatorCheck}
    original = {m.name: m.value for m in campaign_models.ValidatorCheck}
    assert mirror == original


def test_mirrored_status_enum_equals_the_campaigns_enum() -> None:
    """contracts.CheckStatus has the same members and values as campaigns.CheckStatus."""
    mirror = {m.name: m.value for m in contracts.CheckStatus}
    original = {m.name: m.value for m in campaign_models.CheckStatus}
    assert mirror == original


def test_contract_constants_and_setting_keys() -> None:
    """The sequence length, KB limit and the three settings keys are the agreed seam names."""
    assert contracts.SEQUENCE_LENGTH == 3
    assert contracts.MAX_KNOWLEDGE_ITEMS == 5
    assert contracts.SETTING_DRAFT_MODEL == "ai.draft_model"
    assert contracts.SETTING_EMBEDDING_MODEL == "ai.embedding_model"
    assert contracts.SETTING_DRAFT_MAX_CONCURRENCY == "ai.draft_max_concurrency"


def test_engine_protocol_has_the_three_agreed_methods() -> None:
    """DraftingEngine declares draft_sequence, render_email and validate_email."""
    members = {name for name in vars(contracts.DraftingEngine) if not name.startswith("_")}
    assert {"draft_sequence", "render_email", "validate_email"} <= members
    assert typing.get_type_hints(contracts.DraftingEngine.draft_sequence)["return"] is (
        contracts.DraftedSequence
    )


# Method name -> number of arguments after self; the stub ignores them, so None stands in.
ENGINE_METHOD_ARGUMENT_COUNTS = {"draft_sequence": 2, "render_email": 5, "validate_email": 2}


@pytest.mark.parametrize(("method", "argument_count"), ENGINE_METHOD_ARGUMENT_COUNTS.items())
def test_stub_engine_raises_until_the_real_one_is_wired(method: str, argument_count: int) -> None:
    """Every method of the M4-0 stub engine raises NotImplementedError (wired in M4-B6)."""
    engine = get_drafting_engine()
    with pytest.raises(NotImplementedError):
        getattr(engine, method)(*([None] * argument_count))


def test_only_campaigns_wiring_may_import_the_real_engine() -> None:
    """No file under app/ imports app.ai.engine except app/campaigns/wiring.py (and ai itself)."""
    allowed_importer = APP_DIR / "campaigns" / "wiring.py"
    offenders: list[str] = []
    for path in APP_DIR.rglob("*.py"):
        if path == allowed_importer or path.is_relative_to(APP_DIR / "ai"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            if any(n == "app.ai.engine" or n.startswith("app.ai.engine.") for n in names):
                offenders.append(str(path.relative_to(APP_DIR)))
    assert not offenders, offenders
