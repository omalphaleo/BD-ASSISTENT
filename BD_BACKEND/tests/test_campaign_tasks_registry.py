"""Regression test: app.campaigns.tasks must load the whole model registry on its own.

Needed because the worker imports only its task modules, never app.models, so a missing import
in campaigns.tasks crashed draft_sequence with NoReferencedTableError (campaigns.mailbox_id ->
'mailboxes'). pytest and the API import every model, so only a fresh interpreter can catch it.
"""

import subprocess
import sys
import textwrap

# Runs in a clean process: only app.campaigns.tasks is imported, then every mapper is configured.
_SCRIPT = textwrap.dedent(
    """
    import app.campaigns.tasks  # noqa: F401
    from sqlalchemy.orm import configure_mappers

    from app.campaigns.models import Campaign, EmailSequence

    # Mailbox is NOT imported here on purpose: doing so would hide the bug. It must already be
    # registered by importing app.campaigns.tasks alone.
    configure_mappers()
    mapped = {mapper.class_.__name__ for mapper in Campaign.registry.mappers}
    assert {"Campaign", "EmailSequence", "Mailbox"} <= mapped, mapped
    for model in (Campaign, EmailSequence):
        model.__mapper__.primary_key
    print("ok")
    """
)


def test_tasks_module_alone_configures_campaign_mappers() -> None:
    """Fresh interpreter, only campaigns.tasks imported: the three mappers configure cleanly."""
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
