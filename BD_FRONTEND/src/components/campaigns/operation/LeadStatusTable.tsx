"use client";

/**
 * Per-lead sending status of a campaign (task M5-A8).
 *
 * Needed so the rep sees, for every lead, what happened to each of the three emails (status,
 * when, and why one waits), plus the campaign totals by status. The server builds the rows and
 * pages by lead; the screen only shows them.
 */
import { useState } from "react";

import {
  getSendingStatusCampaignsCampaignIdSendingStatusGet,
  type StepCell,
} from "@/lib/outbox/api";
import {
  describeReadFailure,
  PANEL_PAGE_SIZE,
} from "@/lib/campaigns/operation/helpers";
import { deferLabel, formatWhen, statusLabel } from "@/lib/outbox/outbox";
import { useLoaded } from "@/lib/outbox/use-outbox";

/** One step cell: status, time and the reason it waits, or a dash when the step was not queued. */
function Cell({ cell }: Readonly<{ cell: StepCell | null }>) {
  if (!cell) return <td>—</td>;
  return (
    <td>
      {statusLabel(cell.status)}
      <br />
      <small>{formatWhen(cell.when)}</small>
      {cell.defer_reason && (
        <>
          <br />
          <small>{deferLabel(cell.defer_reason)}</small>
        </>
      )}
    </td>
  );
}

/** Renders the totals and one page of leads; `refreshKey` changes when the campaign changed state. */
export default function LeadStatusTable({
  campaignId,
  refreshKey,
}: Readonly<{ campaignId: string; refreshKey: number }>) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useLoaded(
    `status:${campaignId}:${refreshKey}:${offset}`,
    () =>
      getSendingStatusCampaignsCampaignIdSendingStatusGet({
        path: { campaign_id: campaignId },
        query: { limit: PANEL_PAGE_SIZE, offset },
      }),
  );

  if (loading) return <p aria-live="polite">Loading the lead status…</p>;
  if (!data) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? describeReadFailure(undefined)}
      </p>
    );
  }
  return (
    <div>
      <h3>Status per lead</h3>
      <p>
        {Object.entries(data.totals)
          .map(([status, count]) => `${statusLabel(status)}: ${count}`)
          .join(" · ") || "No emails are queued yet."}{" "}
        <button
          className="button button-secondary"
          type="button"
          onClick={reload}
        >
          Refresh
        </button>
      </p>
      {data.items.length > 0 && (
        <table className="data-table">
          <caption className="visually-hidden">
            Sending status of each lead
          </caption>
          <thead>
            <tr>
              <th scope="col">Lead</th>
              <th scope="col">First email</th>
              <th scope="col">Follow-up 1</th>
              <th scope="col">Follow-up 2</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((row) => (
              <tr key={row.person_id}>
                <td>
                  {row.name}
                  <br />
                  <small>{row.company_name ?? "—"}</small>
                </td>
                <Cell cell={row.first_email} />
                <Cell cell={row.follow_up_1} />
                <Cell cell={row.follow_up_2} />
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {data.total > PANEL_PAGE_SIZE && (
        <div className="pager">
          <button
            className="button button-secondary"
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PANEL_PAGE_SIZE))}
          >
            Previous
          </button>
          <span>
            {offset + 1}–{Math.min(offset + PANEL_PAGE_SIZE, data.total)} of{" "}
            {data.total}
          </span>
          <button
            className="button button-secondary"
            type="button"
            disabled={offset + PANEL_PAGE_SIZE >= data.total}
            onClick={() => setOffset(offset + PANEL_PAGE_SIZE)}
          >
            Next
          </button>
        </div>
      )}
    </div>
  );
}
