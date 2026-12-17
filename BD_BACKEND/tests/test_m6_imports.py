"""Guard tests for the M6 import direction that test_m5_imports.py does not already cover (M6-A8).

Needed so the reply pipeline cannot grow an upward import unnoticed: `ai` and `compliance` sit
below `mail`, and `notifications` may read `mail` only through a short list of modules. The M5
guard already forbids mail -> notifications, campaigns -> mail and any network library, so those
rules are not repeated here. Reads every file with the standard ast module; no database is used.
"""

import ast
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent / "app"

# Packages that sit below `mail` in the module direction (ARCHITECTURE.md) and so must never
# import `mail` or `notifications`.
LOWER_PACKAGES = ("ai", "compliance")
UPPER_PACKAGES = ("mail", "notifications")

# The only mail modules notifications may import (M6-A8 decision 3). `models` and
# `reply_contracts` are the read-only seam; `reply_settings` is the one write path of the
# confidence threshold (audited, versioned), which the admin settings API (M6-B5) must reuse.
NOTIFICATIONS_MAY_IMPORT_FROM_MAIL = {
    "app.mail.models",
    "app.mail.reply_contracts",
    "app.mail.reply_settings",
    # M7-A0 (T-471): the frozen M7 contract (status enum, event names, task name) for the mailbox
    # alerts built in M7-B4.
    "app.mail.connection_contracts",
    # T-577: the Graph client of a mailbox, used by approval_email.py to send the rep-to-admin
    # approval email from the rep's own mailbox (same call the staff invites use).
    "app.mail.graph_tokens",
}


def _imported_modules(path: Path) -> set[str]:
    """Return the dotted app.* module names a Python file imports (never the imported symbols)."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app"):
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names if alias.name.startswith("app"))
    return modules


def _in_package(module: str, package: str) -> bool:
    """True when module is app.<package> or a module inside it."""
    root = f"app.{package}"
    return module == root or module.startswith(f"{root}.")


@pytest.mark.parametrize("lower", LOWER_PACKAGES)
@pytest.mark.parametrize("upper", UPPER_PACKAGES)
def test_lower_packages_do_not_import_mail_or_notifications(lower: str, upper: str) -> None:
    """No file under app/ai or app/compliance imports app.mail or app.notifications."""
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for path in (APP_DIR / lower).rglob("*.py")
        for module in sorted(_imported_modules(path))
        if _in_package(module, upper)
    ]
    assert not offenders, offenders


def test_notifications_reads_mail_only_through_the_allowed_modules() -> None:
    """Files under app/notifications import only mail.models, reply_contracts and reply_settings."""
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for path in (APP_DIR / "notifications").rglob("*.py")
        for module in sorted(_imported_modules(path))
        if _in_package(module, "mail") and module not in NOTIFICATIONS_MAY_IMPORT_FROM_MAIL
    ]
    assert not offenders, offenders


def test_the_guard_sees_a_forbidden_import(tmp_path: Path) -> None:
    """Self-check: the scanner reports a forbidden import, so the guards cannot pass blindly."""
    sample = tmp_path / "sample.py"
    sample.write_text("from app.mail.triage import triage_inbound\nimport app.notifications\n")
    modules = _imported_modules(sample)
    assert any(_in_package(module, "mail") for module in modules)
    assert any(_in_package(module, "notifications") for module in modules)
