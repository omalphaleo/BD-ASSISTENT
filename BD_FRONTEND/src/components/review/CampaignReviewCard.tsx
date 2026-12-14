"use client";

/**
 * One campaign of the review list as a shared Accordion panel (tasks T-275, T-211).
 *
 * Needed so a rep or admin sees the queue campaign by campaign. The header shows the campaign name,
 * one badge per status that has sequences (so the badges add up to the sequences in the panel) and
 * "Open campaign". Inside is one table with a group row per status, clickable rows and a Review
 * action; the Checks column says "All checks passed" or the number of issues with the split. The
 * panel only lists and navigates: approval is requested per lead on the campaign page (T-224).
 * Holds no rule.
 */
import Accordion from "@/components/ui/Accordion";
import Badge from "@/components/ui/Badge";
import ButtonLink from "@/components/ui/ButtonLink";
import DataTable, { type Column } from "@/components/ui/DataTable";
import type { SequenceSummary } from "@/lib/review/api";
import {
  GROUP_ORDER,
  SEQUENCE_TONES,
  STATUS_LABELS,
  statusLabel,
  summarizeSequenceChecks,
  type CampaignGroup,
} from "@/lib/review/review";

type Props = Readonly<{
  campaign: CampaignGroup;
  open: boolean;
  onToggle: (open: boolean) => void;
}>;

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

/** Renders the panel of one campaign. */
export default function CampaignReviewCard({ campaign, open, onToggle }: Props) {
  // Rows in status order, so each status forms one run under its group row.
  const rows = campaign.groups.flatMap((group) => group.items);
  return (
    <Accordion
      open={open}
      onToggle={onToggle}
      title={campaign.campaignName}
      summary={
        <span className="review-campaign-pills">
          {GROUP_ORDER.filter((status) => campaign.count(status) > 0).map((status) => (
            <Badge key={status} tone={SEQUENCE_TONES[status]}>
              {campaign.count(status)} {STATUS_LABELS[status]}
            </Badge>
          ))}
        </span>
      }
      actions={<ButtonLink href={`/campaigns/${campaign.campaignId}`}>Open campaign</ButtonLink>}
    >
      <DataTable
        caption={`${campaign.campaignName}: email sequences`}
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
    </Accordion>
  );
}
