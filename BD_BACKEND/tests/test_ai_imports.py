"""Guard test for who may import app.ai and the Gemini SDK (M3-A6, extended in M4-0).

Needed because the ai-adapter rule says only app/ai/gemini.py touches the provider SDK, and
ARCHITECTURE.md allows exactly one upward import: leads/search_api.py uses the NL search task
(main.py is frozen after M3-0, so the route cannot live in app/ai). M4-0 adds the campaigns
package, which sits above ai and may use only the seam: app.ai.contracts and the error classes of
app.ai.adapter (campaigns/wiring.py may also use app.ai.engine, m4.md section 18.3). Everything
else under app/ must stay clear of app.ai. Uses only the standard library ast module; no database.
"""

import ast
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
# The only file outside app/ai allowed to import it, and the app.ai modules it may use.
LEADS_ROUTE_FILE = APP_DIR / "leads" / "search_api.py"
ROUTE_MAY_IMPORT = {"app.ai.nl_search", "app.ai.adapter"}
# main.py mounts the AI assist router (app/ai/field_assist_api.py, URL /content/ai-assist-section).
# content may not import ai, so the route lives in app/ai and only main.py reaches it.
MAIN_FILE = APP_DIR / "main.py"
MAIN_MAY_IMPORT = {"app.ai.field_assist_api"}
# The campaigns package (workstream W2) may use the engine contract and the adapter's errors;
# only wiring.py may also use the real engine.
CAMPAIGNS_DIR = APP_DIR / "campaigns"
# validators: campaigns/review.py re-runs the nine checks on edited drafts.
CAMPAIGNS_MAY_IMPORT = {"app.ai.contracts", "app.ai.adapter", "app.ai.validators"}
CAMPAIGNS_WIRING_FILE = CAMPAIGNS_DIR / "wiring.py"
CAMPAIGNS_WIRING_EXTRA = {"app.ai.engine"}
# M6-A4 exception (approved 2026-12-14): mail triage (M6-A5) calls the reply classifier, so that
# one file may import it and its labels plus the adapter's error classes. ai itself never imports
# mail; the labels are mirrored in ai/classify_schema.py and the threshold is passed in.
MAIL_TRIAGE_FILE = APP_DIR / "mail" / "triage.py"
MAIL_TRIAGE_MAY_IMPORT = {"app.ai.classify", "app.ai.classify_schema", "app.ai.adapter"}
# The only file that may import the Groq SDK.
SDK_FILE = APP_DIR / "ai" / "groq.py"
SDK_PACKAGES = ("groq",)


def _imports(path: Path) -> set[str]:
    """Return every dotted module name a Python file imports (app.* and others)."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def _allowed_ai_modules(path: Path) -> set[str]:
    """Return the app.ai modules this file may import from outside app/ai (often none)."""
    if path == LEADS_ROUTE_FILE:
        return ROUTE_MAY_IMPORT
    if path == MAIN_FILE:
        return MAIN_MAY_IMPORT
    if path == MAIL_TRIAGE_FILE:
        return MAIL_TRIAGE_MAY_IMPORT
    if path.is_relative_to(CAMPAIGNS_DIR):
        extra = CAMPAIGNS_WIRING_EXTRA if path == CAMPAIGNS_WIRING_FILE else set()
        return CAMPAIGNS_MAY_IMPORT | extra
    return set()


def test_only_the_seam_files_import_app_ai_from_outside() -> None:
    """Outside app/ai only search_api.py and the campaigns seam files import app.ai."""
    offenders: list[str] = []
    for path in APP_DIR.rglob("*.py"):
        if path.is_relative_to(APP_DIR / "ai"):
            continue
        allowed_modules = _allowed_ai_modules(path)
        for module in _imports(path):
            if module == "app.ai" or not module.startswith("app.ai."):
                continue
            # "from app.ai.adapter import X" also yields app.ai.adapter.X, so match by prefix.
            allowed = any(module == ok or module.startswith(f"{ok}.") for ok in allowed_modules)
            if not allowed:
                offenders.append(f"{path.relative_to(APP_DIR)} imports {module}")
    assert not offenders, offenders


def test_only_groq_py_imports_the_sdk() -> None:
    """The groq SDK is imported by app/ai/groq.py and by nothing else."""
    offenders = [
        str(path.relative_to(APP_DIR))
        for path in APP_DIR.rglob("*.py")
        if path != SDK_FILE and any(m == "groq" or m.startswith("groq.") for m in _imports(path))
    ]
    assert not offenders, offenders
    assert any(m == "groq" or m.startswith("groq.") for m in _imports(SDK_FILE))


def test_only_local_embeddings_py_imports_fastembed() -> None:
    """The fastembed SDK is touched by app/ai/local_embeddings.py and nothing else (T-605)."""
    sdk_file = APP_DIR / "ai" / "local_embeddings.py"

    def uses_fastembed(path: Path) -> bool:
        return any(m == "fastembed" or m.startswith("fastembed.") for m in _imports(path))

    offenders = [
        str(path.relative_to(APP_DIR))
        for path in APP_DIR.rglob("*.py")
        if path != sdk_file and uses_fastembed(path)
    ]
    assert not offenders, offenders
    assert uses_fastembed(sdk_file)
