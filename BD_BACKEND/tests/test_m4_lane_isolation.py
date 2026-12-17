"""Guard test that the two M4 workstreams meet only at the seam (M4-0).

Needed because W1 (content and AI engine) and W2 (campaigns and review) share one contract,
app/ai/contracts.py, and nothing else (m4.md sections 18 and 20 rule 3). This reads every file
of each lane with the standard ast module and fails if W1 imports campaigns, or W2 imports an
app.ai or app.content module outside the seam. No database is used.
"""

import ast
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"

# W2 may import these from W1's area: the contract and the adapter's error classes (m4.md 18.2),
# plus the content data classes campaigns/models.py already uses (a downward, read-only import).
# Only campaigns/wiring.py may also import app.ai.engine (m4.md 18.3).
W2_MAY_IMPORT = {
    "app.ai.contracts",
    "app.ai.adapter",
    "app.ai.validators",  # campaigns/review.py re-runs the nine checks on edited drafts
    "app.content.models",
    # T-523 company signature: campaigns/drafting.py and review.py read the admin's company
    # details (read_company_profile) and use COMPANY_LINE; both are plain downward imports.
    "app.content.company_profile",
    "app.content.company_rules",
}
WIRING_FILE = APP_DIR / "campaigns" / "wiring.py"
WIRING_EXTRA_ALLOWED = {"app.ai.engine"}
W1_PACKAGES = ("content", "ai")


def _imports(path: Path) -> set[str]:
    """Return the full dotted names of every app.* module a Python file imports."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app"):
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            modules.update(a.name for a in node.names if a.name.startswith("app"))
    return modules


def _is_within(name: str, owned: set[str]) -> bool:
    """True when name is an owned module or something inside one (a symbol or submodule)."""
    return any(name == module or name.startswith(f"{module}.") for module in owned)


def test_w1_files_do_not_import_campaigns() -> None:
    """No file under app/content or app/ai imports app.campaigns (it sits above them)."""
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for package in W1_PACKAGES
        for path in (APP_DIR / package).rglob("*.py")
        for module in sorted(_imports(path))
        if module == "app.campaigns" or module.startswith("app.campaigns.")
    ]
    assert not offenders, offenders


def test_w2_files_use_only_the_seam_from_w1_modules() -> None:
    """campaigns imports only ai.contracts, ai.adapter and content.models from W1 packages."""
    offenders: list[str] = []
    for path in (APP_DIR / "campaigns").rglob("*.py"):
        allowed = set(W2_MAY_IMPORT)
        if path == WIRING_FILE:
            allowed |= WIRING_EXTRA_ALLOWED
        for module in sorted(_imports(path)):
            if module in {"app.ai", "app.content"}:
                continue  # the bare package name appears for "from app.ai import contracts"
            touches_w1 = module.startswith(("app.ai.", "app.content."))
            if touches_w1 and not _is_within(module, allowed):
                offenders.append(f"{path.relative_to(APP_DIR)} imports {module}")
    assert not offenders, offenders


def test_content_does_not_import_ai() -> None:
    """content sits below ai, so approving a knowledge item queues the job by name instead."""
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for path in (APP_DIR / "content").rglob("*.py")
        for module in sorted(_imports(path))
        if module == "app.ai" or module.startswith("app.ai.")
    ]
    assert not offenders, offenders
