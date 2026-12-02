"""Guard: core/clock_service.py may import only app.compliance.models from compliance (M5-A2).

Needed because core sits below compliance; reading the real-sending flag is the one agreed
upward import (ARCHITECTURE.md). Reads the files with ast; no database. Any other import of
compliance, or any compliance import elsewhere in core, fails the test.
"""

import ast
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parent.parent / "app" / "core"
ALLOWED = {"app.compliance.models"}


def _compliance_imports(path: Path) -> set[str]:
    """Dotted names starting with app.compliance that the file imports."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("app.compliance"):
                found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.startswith("app.compliance"))
    return found


def test_only_clock_service_imports_compliance_and_only_its_models() -> None:
    """No core file except clock_service.py imports compliance; it imports only the models."""
    offenders = [
        f"{path.name} imports {module}"
        for path in CORE_DIR.glob("*.py")
        for module in sorted(_compliance_imports(path))
        if path.name != "clock_service.py" or module not in ALLOWED
    ]
    assert not offenders, offenders
