"use client";

/**
 * One campaign of the Review list as an expandable row (T-535).
 *
 * Needed so the list shows a campaign on one line: chevron, name, "N sequences, Created on …",
 * its status badge, and two buttons: Review (opens the first sequence in review order, the same
 * page the old per-lead Review button opened) and Open campaign (the campaign page). Opening the
 * row shows the three panels, loaded only then. Where the campaign list could not be read the
 * badge and the date are left out rather than guessed. Holds no rule.
 */
import ReviewIcon from "@/components/review/ReviewIcons";
import ReviewRowDetails from "@/components/review/ReviewRowDetails";
import CampaignSequenceTable from "@/components/review/CampaignSequenceTable";
import Badge from "@/components/ui/Badge";
import ButtonLink from "@/components/ui/ButtonLink";
import { campaignStatusTone, formatDate, statusLabel as campaignStatusLabel } from "@/lib/campaigns/campaigns";
import { rowMetaLine, type CampaignRowData } from "@/lib/review/campaign-rows";

/** Renders the row; `campaignView` adds the per-lead table (the single-campaign page). */
export default function ReviewCampaignRow({
  row,
  open,
  onToggle,
  campaignView,
}: Readonly<{
  row: CampaignRowData;
  open: boolean;
  onToggle: (open: boolean) => void;
  campaignView: boolean;
}>) {
  const panelId = `review-row-${row.campaignId}`;
  const tone = row.status ? campaignStatusTone(row.status) : "neutral";
  return (
    <li className="review-row" data-open={open}>
      <div className="review-row-main">
        <button
          type="button"
          className="review-row-toggle"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => onToggle(!open)}
        >
          <span className="review-row-chevron" aria-hidden="true">
            <ReviewIcon kind="chevron" size={16} />
          </span>
          <span className="review-row-text">
            <span className="review-row-name">{row.campaignName}</span>
            <span className="review-row-meta">{rowMetaLine(row, formatDate)}</span>
          </span>
        </button>
        <span className="review-row-badge">
          {row.status && (
            <Badge tone={tone}>
              <span aria-hidden="true" className="badge-icon">
                <ReviewIcon
                  kind={tone === "danger" ? "fail" : tone === "success" ? "pass" : tone === "warning" ? "warning" : "generating"}
                  size={14}
                />
              </span>
              {campaignStatusLabel(row.status)}
            </Badge>
          )}
        </span>
        <span className="review-row-actions">
          <ButtonLink
            variant="primary"
            href={`/review/${row.sequences[0].id}`}
            aria-label={`Review ${row.campaignName}`}
          >
            <ReviewIcon kind="eye" size={16} />
            Review
          </ButtonLink>
          <ButtonLink variant="secondary" href={`/campaigns/${row.campaignId}`} aria-label={`Open campaign ${row.campaignName}`}>
            Open campaign
          </ButtonLink>
        </span>
      </div>
      {open && (
        <div id={panelId} className="review-row-body">
          <ReviewRowDetails row={row} campaignView={campaignView} />
          {campaignView && (
            <CampaignSequenceTable campaignName={row.campaignName} rows={row.sequences} />
          )}
        </div>
      )}
    </li>
  );
}
