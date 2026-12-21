"""Operator tool: show which knowledge items would be supplied for one lead (T-618).

Needed so the similarity threshold (`KNOWLEDGE_MIN_SIMILARITY`) can be tuned on real data instead
of guessed: run `python -m app.ai.knowledge_probe --lead-id <id> [--campaign-id <id>]` in the api
container. For that lead it prints every candidate item's role, similarity score and title, and
marks the ones the draft engine would really supply under the current settings. It uses the same
code as drafting (query text, candidate rules, scoring, selection), only reads the database and
never writes or calls an AI model; the embedding is the local model. Like reembed_all it is an
operator command (whoever can run it in the container is an admin), not an API route. The output
holds the lead's industry, size band, job title and technologies (already sent to retrieval),
never a name, email address, phone number or LinkedIn URL.
"""

import argparse
import sys
import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.ai.adapter import AiError, EmbeddingProvider, build_embedding_provider
from app.ai.contracts import LeadFacts
from app.ai.engine import retrieval_text
from app.ai.retrieval import RetrievalQuery, embed_lead_query, score_candidates, select_supplied
from app.config import Settings, get_settings
from app.content.guidance import pick_industry_key, pick_size_key, resolve_profiles
from app.db import get_engine
from app.leads.models import Company, Person


class ProbeError(Exception):
    """A readable problem with the arguments (unknown lead, lead not in the campaign)."""


def lead_facts_for_probe(person: Person, company: Company | None) -> LeadFacts:
    """The company-level facts retrieval uses for a lead (no contact field exists on LeadFacts)."""
    return LeadFacts(
        first_name=person.first_name,
        job_title=person.title,
        industry=company.industry if company else None,
        employee_count=company.employee_count if company else None,
        technologies=tuple(company.technologies) if company else (),
    )


def _check_campaign_membership(db: Session, campaign_id: uuid.UUID, person_id: uuid.UUID) -> None:
    """Raise ProbeError unless the lead is in the campaign (a read-only sanity check).

    Retrieval does not depend on the campaign; the option only guards against probing a lead
    that is not part of the campaign you are tuning for.
    """
    found = db.execute(
        text("SELECT 1 FROM campaign_leads WHERE campaign_id = :c AND person_id = :p"),
        {"c": campaign_id, "p": person_id},
    ).first()
    if found is None:
        raise ProbeError("that lead is not in that campaign")


def build_report(
    db: Session,
    lead_id: uuid.UUID,
    settings: Settings,
    campaign_id: uuid.UUID | None = None,
    provider: EmbeddingProvider | None = None,
) -> str:
    """The probe's printable report for one lead.

    `provider` is the query embedder; the configured local model when None (tests pass a fake).

    Raises:
        ProbeError: the lead does not exist, or is not in the given campaign.
    """
    person = db.get(Person, lead_id)
    if person is None:
        raise ProbeError("no such lead")
    if campaign_id is not None:
        _check_campaign_membership(db, campaign_id, lead_id)
    company = db.get(Company, person.company_id) if person.company_id else None
    lead = lead_facts_for_probe(person, company)
    guidance = resolve_profiles(db, lead.industry, lead.employee_count)
    query = RetrievalQuery(
        size=pick_size_key(db, lead.employee_count),
        industry=pick_industry_key(lead.industry),
        query_text=retrieval_text(lead, guidance),
    )
    lines = [
        f"query text: {query.query_text}",
        f"size band: {query.size.value if query.size else 'unknown'}; "
        f"industry: {query.industry.value if query.industry else 'unknown'}",
        f"threshold: {settings.knowledge_min_similarity}; max proof: "
        f"{settings.knowledge_max_proof_items}; max offering: "
        f"{settings.knowledge_max_offering_items}",
    ]
    try:
        vector = embed_lead_query(
            db, query, provider=provider or build_embedding_provider(settings), settings=settings
        )
    except AiError as error:
        lines.append(f"the query embedding failed ({type(error).__name__}): nothing is supplied")
        return "\n".join(lines)
    scored = score_candidates(db, query, vector)
    supplied = {entry.item.id for entry in select_supplied(scored, settings)}
    lines.append(f"candidates: {len(scored)}; supplied: {len(supplied)}")
    lines += [
        f"{'SUPPLIED' if entry.item.id in supplied else 'left out':9} "
        f"{entry.role.value:9} {entry.similarity:7.4f}  {entry.item.title}"
        for entry in scored
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Command-line entry: parse the arguments, print the report, return the exit code."""
    parser = argparse.ArgumentParser(description="Show the knowledge items supplied for a lead.")
    parser.add_argument("--lead-id", type=uuid.UUID, required=True, help="the lead's person id")
    parser.add_argument("--campaign-id", type=uuid.UUID, help="optionally check the lead is in it")
    args = parser.parse_args(argv)
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    with factory() as session:
        try:
            report = build_report(session, args.lead_id, get_settings(), args.campaign_id)
        except ProbeError as error:
            sys.stderr.write(f"error: {error}\n")
            return 1
    sys.stdout.write(report + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
