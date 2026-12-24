"""Export stored three-email drafts to a JSON file for scoring (T-697).

Needed because app/ai/score_drafts.py may not read campaign tables (ai sits below campaigns).
It only reads; nothing is drafted, sent or written to the database. The file holds lead data,
so keep it in logs/ (git-ignored).

    python -m app.campaigns.export_drafts logs/scores/drafts.json
"""

import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campaigns.drafting import build_lead_facts
from app.campaigns.models import CampaignLead, EmailDraft, EmailSequence
from app.leads.models import Company, Person


def drafts_from_db(db: Session) -> list[dict[str, Any]]:
    """Every complete stored sequence with the lead facts it is written from."""
    records = []
    rows = db.execute(
        select(EmailSequence, CampaignLead).join(
            CampaignLead, CampaignLead.id == EmailSequence.campaign_lead_id
        )
    ).all()
    for sequence, lead in rows:
        drafts = db.scalars(select(EmailDraft).where(EmailDraft.sequence_id == sequence.id)).all()
        if len(drafts) != 3:
            continue
        person = db.get_one(Person, lead.person_id)
        company = db.get(Company, person.company_id) if person.company_id else None
        ordered = sorted(drafts, key=lambda draft: list(type(draft.step)).index(draft.step))
        records.append(
            {
                "id": str(sequence.id),
                "lead": asdict(build_lead_facts(person, company)),
                "emails": [dict(draft.ai_sections) for draft in ordered],  # type: ignore[call-overload]
            }
        )
    return records


def main(argv: Sequence[str] | None = None) -> None:
    """Write every stored draft to the file named on the command line."""
    arguments = sys.argv[1:] if argv is None else list(argv)
    if len(arguments) != 1:
        raise SystemExit("usage: python -m app.campaigns.export_drafts OUTPUT.json")
    from app.db import SessionLocal

    with SessionLocal() as db:
        records = drafts_from_db(db)
    out = Path(arguments[0])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    sys.stdout.write(f"exported {len(records)} sequences to {out}\n")


if __name__ == "__main__":
    main()
