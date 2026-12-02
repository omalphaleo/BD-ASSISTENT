"""Campaign results CSV: one row per recipient with each step's status and date (M5-A8).

Needed so a rep can hand a manager the outcome of a campaign (Q-DATA-07, D-087). All roles may
export within what they can already see (the owning rep, or any manager or admin). Every cell
is neutralised against spreadsheet formula injection (core.csv_safety). One audit event per
download holds the campaign id and the row count, never addresses or names. The `reply_category`
column stays empty until replies are classified (M6).
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.audit.services import AuditAction, record
from app.core.csv_safety import csv_text
from app.core.models import User
from app.core.permissions import Permission
from app.outreach import progress
from app.outreach.schemas import LeadSendingRow, StepCell

# Most recipients one export may hold; more are refused, never cut (like the lead export).
MAX_RESULTS_ROWS = 50_000

RESULTS_HEADER = (
    "name",
    "title",
    "company",
    "email",
    "first_email_status",
    "first_email_date",
    "follow_up_1_status",
    "follow_up_1_date",
    "follow_up_2_status",
    "follow_up_2_date",
    "reply_category",
)


class ResultsTooLargeError(Exception):
    """More recipients than one export may hold.

    Attributes:
        total: How many recipients the campaign has.
        limit: The most one export may hold.
    """

    def __init__(self, total: int, limit: int) -> None:
        super().__init__(f"{total} recipients; one export holds at most {limit}")
        self.total = total
        self.limit = limit


@dataclass(frozen=True, slots=True)
class ResultsExport:
    """The finished CSV text and how many recipient rows it holds."""

    csv: str
    row_count: int


def _cells(cell: StepCell | None) -> list[object]:
    """Status and ISO date of a step; two empty cells when the step was never queued."""
    if cell is None:
        return ["", ""]
    return [cell.status, cell.when.isoformat()]


def _line(row: LeadSendingRow) -> list[object]:
    """One CSV line of a recipient (reply category empty until M6)."""
    return [
        row.name,
        row.title,
        row.company_name,
        row.recipient_address,
        *_cells(row.first_email),
        *_cells(row.follow_up_1),
        *_cells(row.follow_up_2),
        "",
    ]


def export_results(
    db: Session, actor: User, campaign_id: uuid.UUID, *, ip_address: str | None = None
) -> ResultsExport:
    """Build the results CSV of a campaign and audit the download (D-087).

    Raises:
        PermissionDeniedError: the actor may not export CSV.
        CampaignNotFoundError: no such campaign, or it is another rep's.
        ResultsTooLargeError: more than MAX_RESULTS_ROWS recipients. Nothing is audited.
    """
    campaign = progress.load_visible_campaign(db, actor, campaign_id, Permission.EXPORT_CSV)
    total = progress.count_leads(db, campaign.id)
    if total > MAX_RESULTS_ROWS:
        raise ResultsTooLargeError(total, MAX_RESULTS_ROWS)
    rows = progress.load_all_rows(db, campaign.id)
    record(
        db,
        action=AuditAction.EXPORT_CAMPAIGN_RESULTS_DOWNLOADED,
        actor_user_id=actor.id,
        object_type="campaign",
        object_id=str(campaign.id),
        summary={"row_count": len(rows)},
        ip_address=ip_address,
    )
    db.commit()
    return ResultsExport(
        csv=csv_text(RESULTS_HEADER, [_line(row) for row in rows]), row_count=len(rows)
    )
