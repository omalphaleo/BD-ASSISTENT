"use client";

/**
 * The per-lead table of one campaign on the single-campaign Review view (T-275, T-211, T-535).
 *
 * Needed so a rep reaching /review?campaign={id} (from the campaign page) can still open every
 * sequence of that campaign, one row per lead with its checks and a Review action, after the
 * list page became one row per campaign. Lists and links only: approval is requested per lead on
 * the campaign page (T-224). Holds no rule.
 */
import Badge from "@/components/ui/Badge";
import ButtonLink from "@/components/ui/ButtonLink";
import DataTable, { type Column } from "@/components/ui/DataTable";
import type { SequenceSummary } from "@/lib/review/api";
import { statusLabel, summarizeSequenceChecks } from "@/lib/review/review";

/** Columns of the table; the first cell is the row's link, the last is the Review button. */
const COLUMNS: readonly Column<SequenceSummary>[] = [
  { key: "lead", header: "Lead", cell: (item) => item.lead_name, truncateText: (item) => item.lead_name },
  {
    key: "company",
    header: "Company",
    cell: (item) => item.company_name ?? "—",
    truncateText: (item) => item.company_name ?? "—",
  },
  {
    key: "checks",
    header: "Checks",
    cell: (item) => {
      const checks = summarizeSequenceChecks(item);
      return (
        <span className="review-checks">
          <Badge tone={checks.tone}>
            {checks.tone === "success" && <span aria-hidden="true" className="badge-icon">✓</span>}
            {checks.tone === "danger" || checks.tone === "warning" ? <span aria-hidden="true" className="badge-icon">⚠</span> : null}
            {checks.text}
          </Badge>
          {checks.detail && <span className="review-checks-detail">{checks.detail}</span>}
        </span>
      );
    },
  },
  {
    key: "action",
    header: "Action",
    width: "110px",
    cell: (item) => (
      <ButtonLink href={`/review/${item.id}`} size="sm" aria-label={`Review ${item.lead_name}`}>
        Review
      </ButtonLink>
    ),
  },
];

/** Renders the table of the given sequences (already in review order), grouped by status. */
export default function CampaignSequenceTable({
  campaignName,
  rows,
}: Readonly<{ campaignName: string; rows: readonly SequenceSummary[] }>) {
  return (
    <DataTable
      caption={`${campaignName}: email sequences`}
      columns={COLUMNS}
      rows={rows}
      rowId={(item) => item.id}
      rowHref={(item) => `/review/${item.id}`}
      noun={["sequence", "sequences"]}
      groupBy={{
        key: (item) => item.status,
        label: (key, count) => `${statusLabel(key)} (${count})`,
      }}
    />
  );
}
