"use client";

/**
 * One campaign of the review queue as a collapsible card (task T-275).
 *
 * Needed so a rep sees the queue campaign by campaign instead of one mixed list: the header shows
 * the campaign name and a count per status, with a header link that stays available when collapsed.
 * The open card lists that campaign's sequences in Ready, Needs attention, Generating, Approved and
 * Cancelled sub-sections. Every table uses the same fixed column widths, so Lead, Company, Checks
 * and Open line up down the whole card. The card is read and navigate only: "Open" goes to a
 * sequence and "Open campaign" to the campaign page, where the rep requests approval for each lead
 * (T-224). Holds no rule.
 */
import Link from "next/link";
import { useId, useState } from "react";

import type { SequenceStatus, SequenceSummary } from "@/lib/review/api";
import { STATUS_LABELS, type CampaignGroup } from "@/lib/review/review";

type Props = Readonly<{
  campaign: CampaignGroup;
  defaultOpen: boolean;
}>;

/**
 * The badge class of a count pill in a campaign header, using the same colours as /campaigns:
 * Ready and Generating amber (like Waiting for Approval), Approved green, Cancelled and Needs
 * attention red (like a cancelled campaign). A count of 0 stays a plain grey badge so an empty
 * "0 Cancelled" does not look like a warning.
 */
function countPillClass(status: SequenceStatus, count: number): string {
  if (count === 0) return "badge";
  switch (status) {
    case "approved":
      return "badge badge-ok";
    case "ready":
    case "generating":
    case "waiting_for_approval":
      return "badge badge-warn";
    default:
      return "badge badge-danger";
  }
}

/** The text of the Checks cell: failures first, then warnings, otherwise Clean. */
function checksText(item: SequenceSummary): string {
  if (item.failure_count > 0) return `${item.failure_count} failed`;
  if (item.warning_count > 0) {
    return `${item.warning_count} warning${item.warning_count === 1 ? "" : "s"}`;
  }
  return "Clean";
}

/** Renders the collapsible card of one campaign. */
export default function CampaignReviewCard({ campaign, defaultOpen }: Props) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();
  // The same pills for every campaign: Ready, Approved and Cancelled always (even at 0), the two
  // other states only when the campaign has some.
  const pills: { status: SequenceStatus; count: number }[] = [
    { status: "ready", count: campaign.count("ready") },
    { status: "approved", count: campaign.count("approved") },
    { status: "rejected", count: campaign.count("rejected") },
    ...(campaign.count("needs_attention") > 0
      ? [
          {
            status: "needs_attention" as const,
            count: campaign.count("needs_attention"),
          },
        ]
      : []),
    ...(campaign.count("generating") > 0
      ? [{ status: "generating" as const, count: campaign.count("generating") }]
      : []),
  ];

  return (
    <section
      className="card review-campaign"
      aria-label={`Campaign ${campaign.campaignName}`}
    >
      <h2 className="review-campaign-heading">
        <button
          type="button"
          className="review-campaign-toggle"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen((current) => !current)}
        >
          <span className="review-campaign-name">{campaign.campaignName}</span>
          <span className="review-campaign-pills">
            {pills.map((pill) => (
              <span
                className={countPillClass(pill.status, pill.count)}
                key={pill.status}
              >
                {pill.count} {STATUS_LABELS[pill.status]}
              </span>
            ))}
          </span>
        </button>
        <span className="review-campaign-heading-actions">
          <Link
            className="button button-secondary review-campaign-open"
            href={`/campaigns/${campaign.campaignId}`}
            onClick={(event) => event.stopPropagation()}
          >
            Open campaign
          </Link>
          <button
            type="button"
            className="review-campaign-chevron-toggle"
            aria-label={open ? "Collapse campaign" : "Expand campaign"}
            aria-expanded={open}
            aria-controls={bodyId}
            onClick={() => setOpen((current) => !current)}
          >
            <span
              className={`review-campaign-chevron ${open ? "review-campaign-chevron-open" : ""}`}
              aria-hidden="true"
            />
          </button>
        </span>
      </h2>

      {open && (
        <div id={bodyId} className="review-campaign-body">
          {campaign.groups.map((group) => (
            <section
              key={group.status}
              className="review-status-group"
              aria-label={group.label}
            >
              <div className="review-status-head">
                <h3>
                  {group.label} ({group.items.length})
                </h3>
              </div>
              <table className="data-table ui-data-table review-table">
                <caption className="visually-hidden">
                  {campaign.campaignName}: {group.label} sequences
                </caption>
                {/* The same widths in every table of the card keep the columns aligned. */}
                <colgroup>
                  <col className="review-col-lead" />
                  <col className="review-col-company" />
                  <col className="review-col-checks" />
                  <col className="review-col-open" />
                </colgroup>
                <thead>
                  <tr>
                    <th scope="col">Lead</th>
                    <th scope="col">Company</th>
                    <th scope="col">Checks</th>
                    <th scope="col">
                      <span className="visually-hidden">Open</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {group.items.map((item) => (
                    <tr key={item.id}>
                      <td className="review-clip" title={item.lead_name}>
                        {item.lead_name}
                      </td>
                      <td
                        className="review-clip"
                        title={item.company_name ?? undefined}
                      >
                        {item.company_name ?? "—"}
                      </td>
                      <td>{checksText(item)}</td>
                      <td>
                        <Link href={`/review/${item.id}`}>Open</Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          ))}
        </div>
      )}
    </section>
  );
}
