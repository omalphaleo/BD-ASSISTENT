"use client";

/**
 * Per-lead sending status of a campaign (task M5-A8).
 *
 * Shows the totals as color-coded status pills alongside Refresh in the card header, and each
 * lead's three email step statuses inside a structured elevated table card.
 */
import { useState } from "react";

import {
  describeReadFailure,
  PANEL_PAGE_SIZE,
} from "@/lib/campaigns/operation/helpers";
import {
  getSendingStatusCampaignsCampaignIdSendingStatusGet,
  type StepCell,
} from "@/lib/outbox/api";
import {
  deferLabel,
  formatWhen,
  outboxStatusBadgeClass,
  statusLabel,
} from "@/lib/outbox/outbox";
import { useLoaded } from "@/lib/outbox/use-outbox";

/** One step cell: status badge, time and the reason it waits, or a dash when not queued. */
function Cell({ cell }: Readonly<{ cell: StepCell | null }>) {
  if (!cell) return <td className="campaign-cell-empty">—</td>;
  return (
    <td>
      <div className="campaign-step-cell">
        <span className={outboxStatusBadgeClass(cell.status)}>
          {statusLabel(cell.status)}
        </span>
        <span className="campaign-cell-time">{formatWhen(cell.when)}</span>
        {cell.defer_reason && (
          <span className="campaign-cell-reason">{deferLabel(cell.defer_reason)}</span>
        )}
      </div>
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

  if (loading) {
    return (
      <section className="card campaign-table-card" aria-label="Status per lead">
        <p aria-live="polite">Loading the lead status…</p>
      </section>
    );
  }
  if (!data) {
    return (
      <section className="card campaign-table-card" aria-label="Status per lead">
        <p className="notice notice-error" role="alert">
          {error ?? describeReadFailure(undefined)}
        </p>
      </section>
    );
  }

  const totalEntries = Object.entries(data.totals);

  return (
    <section className="card campaign-table-card" aria-label="Status per lead">
      <div className="campaign-card-head">
        <div className="campaign-card-head-left">
          <h3 className="campaign-card-title">Status per lead</h3>
          {totalEntries.length > 0 ? (
            <div className="campaign-totals-badges" aria-label="Status totals">
              {totalEntries.map(([status, count]) => (
                <span key={status} className={outboxStatusBadgeClass(status)}>
                  {statusLabel(status)}: {count}
                </span>
              ))}
            </div>
          ) : (
            <span className="campaign-card-meta">No emails are queued yet.</span>
          )}
        </div>
        <button
          className="button button-secondary"
          type="button"
          onClick={reload}
        >
          Refresh
        </button>
      </div>

      {data.items.length > 0 && (
        <div className="campaign-table-scroll">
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
                    <div className="campaign-lead-cell">
                      <span className="campaign-lead-cell-name">{row.name}</span>
                      <span className="campaign-lead-cell-company">
                        {row.company_name ?? "—"}
                      </span>
                    </div>
                  </td>
                  <Cell cell={row.first_email} />
                  <Cell cell={row.follow_up_1} />
                  <Cell cell={row.follow_up_2} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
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
    </section>
  );
}
