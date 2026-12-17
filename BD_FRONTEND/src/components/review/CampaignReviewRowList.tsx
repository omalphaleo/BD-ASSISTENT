"use client";

/**
 * The white card that holds the Review list's campaign rows with thin dividers (T-535).
 *
 * Needed so ReviewQueue stays short: it only decides which rows to show, this component draws
 * them as one list with the same row height for every campaign. Holds no rule.
 */
import ReviewCampaignRow from "@/components/review/ReviewCampaignRow";
import type { CampaignRowData } from "@/lib/review/campaign-rows";

/** Renders the rows; `openIds` are the expanded ones. */
export default function CampaignReviewRowList({
  rows,
  openIds,
  onToggle,
  campaignView,
}: Readonly<{
  rows: readonly CampaignRowData[];
  openIds: readonly string[];
  onToggle: (campaignId: string, open: boolean) => void;
  campaignView: boolean;
}>) {
  return (
    <ul className="review-row-list" aria-label="Campaigns to review">
      {rows.map((row) => (
        <ReviewCampaignRow
          key={row.campaignId}
          row={row}
          open={openIds.includes(row.campaignId)}
          onToggle={(open) => onToggle(row.campaignId, open)}
          campaignView={campaignView}
        />
      ))}
    </ul>
  );
}
