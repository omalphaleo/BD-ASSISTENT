"""Guard tests for the M5 import direction and for "nothing leaves the machine" (M5-A0).

Needed because M5 adds three modules above campaigns (outreach, mail, notifications) and must
not create an upward import or a network dependency before the real sender exists (M7).
Reads every file with the standard ast module; no database is used. m5.md section 12, rules 2, 4.
"""

import ast
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent / "app"
M5_PACKAGES = ("outreach", "mail", "notifications")
# The only mail module outreach may import (m5.md section 12, rule 2): the Sender contract.
# M5-A7 (approved 2026-12-01): also app.mail.senders, the one module that picks the sender and
# builds the email, so outreach never knows which sender (mock now, Graph in M7) is in use.
# M7-A0 (T-471): also app.mail.connection_contracts, the frozen M7 seam (provider switch, gate
# status check and typed Graph errors) so the gate and the send path never import Graph code.
OUTREACH_MAY_IMPORT_FROM_MAIL = {
    "app.mail.contracts",
    "app.mail.senders",
    "app.mail.connection_contracts",
}
# M7-A0 (T-471 decision 2): the only files that may import an HTTP client. The Graph client makes
# the Graph calls and the OAuth module calls Microsoft's token endpoint; every other file under
# outreach, mail and notifications still fails the network guard.
HTTP_CLIENT_MODULES = {"httpx"}
MAY_IMPORT_HTTP_CLIENT = {"mail/graph_client.py", "mail/oauth.py"}
# M5-A7 decision 8: the only notifications module outreach may import (the failed-send alert).
# approval_email: the rep-to-admin approval email queued by the request endpoints in
# outreach/control_api.py (T-577).
OUTREACH_MAY_IMPORT_FROM_NOTIFICATIONS = {
    "app.notifications.services",
    "app.notifications.approval_email",
}
# T-245 (approved 2026-12-10): the only outreach module campaigns may import, and only from
# campaigns/services.py: the Mailbox model, read to show the sender on the campaign list.
CAMPAIGNS_MAY_IMPORT_FROM_OUTREACH = {"app.outreach.models"}
# Libraries that open a network connection. M5 has only the MockSender; Graph arrives in M7.
NETWORK_MODULES = {
    "socket",
    "ssl",
    "smtplib",
    "imaplib",
    "poplib",
    "ftplib",
    "http.client",
    "urllib",
    "urllib.request",
    "requests",
    "httpx",
    "aiohttp",
    "msal",
    "msgraph",
    "azure",
}


def _imports(path: Path, prefix: str) -> set[str]:
    """Return the dotted names a Python file imports that start with prefix (symbols included)."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith(prefix):
                modules.add(node.module)
                modules.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            modules.update(a.name for a in node.names if a.name.startswith(prefix))
    return modules


def _is_allowed(name: str, allowed: set[str]) -> bool:
    """True when name is an allowed module or a symbol imported from one (`_imports` lists both)."""
    return any(name == module or name.startswith(f"{module}.") for module in allowed)


def _in_package(name: str, package: str) -> bool:
    """True when name is app.<package> or a module or symbol inside it."""
    root = f"app.{package}"
    return name == root or name.startswith(f"{root}.")


@pytest.mark.parametrize("package", M5_PACKAGES)
def test_campaigns_does_not_import_m5_modules(package: str) -> None:
    """No file under app/campaigns imports outreach, mail or notifications (they sit above it).

    The one exception (approved 2026-12-10, T-245): campaigns/services.py may import the
    read-only Mailbox model from app.outreach.models to show each campaign's sender.
    """
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for path in (APP_DIR / "campaigns").rglob("*.py")
        for module in sorted(_imports(path, "app"))
        if _in_package(module, package)
        and not (
            path.name == "services.py" and _is_allowed(module, CAMPAIGNS_MAY_IMPORT_FROM_OUTREACH)
        )
    ]
    assert not offenders, offenders


def test_outreach_reaches_mail_only_through_its_contracts() -> None:
    """Files under app/outreach import only app.mail.contracts from the mail package."""
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for path in (APP_DIR / "outreach").rglob("*.py")
        for module in sorted(_imports(path, "app"))
        if _in_package(module, "mail")
        and not _is_allowed(module, OUTREACH_MAY_IMPORT_FROM_MAIL)
        and module != "app.mail"
    ]
    assert not offenders, offenders


def test_outreach_reaches_notifications_only_through_its_service() -> None:
    """Files under app/outreach import only app.notifications.services (the failed-send alert)."""
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for path in (APP_DIR / "outreach").rglob("*.py")
        for module in sorted(_imports(path, "app"))
        if _in_package(module, "notifications")
        and not _is_allowed(module, OUTREACH_MAY_IMPORT_FROM_NOTIFICATIONS)
        and module != "app.notifications"
    ]
    assert not offenders, offenders


def test_mail_does_not_import_notifications() -> None:
    """No file under app/mail imports app.notifications (notifications sits above mail)."""
    offenders = [
        f"{path.relative_to(APP_DIR)} imports {module}"
        for path in (APP_DIR / "mail").rglob("*.py")
        for module in sorted(_imports(path, "app"))
        if _in_package(module, "notifications")
    ]
    assert not offenders, offenders


def test_m5_packages_import_no_network_library() -> None:
    """No file under outreach, mail or notifications imports a library that can use the network."""
    offenders: list[str] = []
    for package in M5_PACKAGES:
        for path in (APP_DIR / package).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    if name in NETWORK_MODULES or name.split(".")[0] in NETWORK_MODULES:
                        relative = path.relative_to(APP_DIR).as_posix()
                        # M7: only the two named files may use the HTTP client, nothing else.
                        if name.split(".")[0] in HTTP_CLIENT_MODULES and (
                            relative in MAY_IMPORT_HTTP_CLIENT
                        ):
                            continue
                        offenders.append(f"{relative} imports {name}")
    assert not offenders, offenders


def test_http_client_exemption_covers_only_the_graph_client_and_oauth_files() -> None:
    """The M7 exemption names exactly two files and only for httpx; sockets stay forbidden."""
    assert MAY_IMPORT_HTTP_CLIENT == {"mail/graph_client.py", "mail/oauth.py"}
    assert HTTP_CLIENT_MODULES == {"httpx"}
    assert {"socket", "requests", "msal", "msgraph"} <= NETWORK_MODULES
