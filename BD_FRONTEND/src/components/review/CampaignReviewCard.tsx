"use client";

/**
 * One campaign of the review queue as a collapsible card (task T-275).
 *
 * Needed so a rep sees the queue campaign by campaign instead of one mixed list: the header shows
 * the campaign name and a count per status, and the open card lists that campaign's sequences in
 * Ready, Needs attention, Generating, Approved and Cancelled sub-sections. Every table uses the
 * same fixed column widths, so Lead, Company, Checks and Open line up down the whole card. The
 * campaign's "Select all clean" and "Approve selected" act on its own Ready rows only. Holds no
 * rule: the server re-checks every sequence on bulk approval.
 */
import Link from "next/link";
import { useId, useState } from "react";

import type { SequenceStatus, SequenceSummary } from "@/lib/review/api";
import {
  isCleanReady,
  STATUS_LABELS,
  type CampaignGroup,
} from "@/lib/review/review";

type Props = Readonly<{
  campaign: CampaignGroup;
  /** Only a rep may tick rows and bulk-approve (managers and admins read the queue). */
  isRep: boolean;
  selected: ReadonlySet<string>;
  defaultOpen: boolean;
  onToggle: (id: string) => void;
  /** Ticks every clean Ready row of this campaign, or clears them when all are ticked. */
  onToggleAllClean: (campaign: CampaignGroup) => void;
  /** Asks to approve this campaign's ticked rows (the screen shows the confirmation). */
  onApprove: (campaign: CampaignGroup) => void;
  busy: boolean;
}>;

/**
 * The badge class of a count pill in a campaign header, using the same colours as /campaigns:
 * Ready and Generating amber (like Awaiting review), Approved green, Cancelled and Needs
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
export default function CampaignReviewCard({
  campaign,
  isRep,
  selected,
  defaultOpen,
  onToggle,
  onToggleAllClean,
  onApprove,
  busy,
}: Props) {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();
  const clean = campaign.cleanReady;
  const chosenHere = clean.filter((item) => selected.has(item.id)).length;
  const allChosen = clean.length > 0 && chosenHere === clean.length;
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
          <span
            className={`review-campaign-chevron ${open ? "review-campaign-chevron-open" : ""}`}
            aria-hidden="true"
          />
        </button>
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
                {isRep && group.status === "ready" && clean.length > 0 && (
                  <div className="row-actions">
                    <button
                      className="button button-secondary"
                      type="button"
                      onClick={() => onToggleAllClean(campaign)}
                    >
                      {allChosen
                        ? "Clear selection"
                        : `Select all ${clean.length} clean`}
                    </button>
                    <button
                      className="button"
                      type="button"
                      disabled={
                        busy || chosenHere === 0 || !campaign.draftsApproved
                      }
                      title={
                        campaign.draftsApproved
                          ? undefined
                          : "Waiting for the admin to approve the drafts"
                      }
                      onClick={() => onApprove(campaign)}
                    >
                      Approve selected ({chosenHere})
                    </button>
                  </div>
                )}
              </div>
              <table className="data-table ui-data-table review-table">
                <caption className="visually-hidden">
                  {campaign.campaignName}: {group.label} sequences
                </caption>
                {/* The same widths in every table of the card keep the columns aligned. */}
                <colgroup>
                  {isRep && <col className="review-col-select" />}
                  <col className="review-col-lead" />
                  <col className="review-col-company" />
                  <col className="review-col-checks" />
                  <col className="review-col-open" />
                </colgroup>
                <thead>
                  <tr>
                    {isRep && <th scope="col">Select</th>}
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
                      {isRep && (
                        <td>
                          {group.status === "ready" && isCleanReady(item) ? (
                            <input
                              type="checkbox"
                              aria-label={`Select ${item.lead_name}`}
                              checked={selected.has(item.id)}
                              onChange={() => onToggle(item.id)}
                            />
                          ) : null}
                        </td>
                      )}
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
