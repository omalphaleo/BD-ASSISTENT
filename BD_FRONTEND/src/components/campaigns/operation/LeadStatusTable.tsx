"use client";

/**
 * Per-lead sending status of a campaign (task M5-A8).
 *
 * Shows the totals as status pills with an "Auto-updates every 30s" note (30 s polling while work
 * is pending), and each lead's three email step statuses. A due first email reads "Sending";
 * follow-ups stay "Planned" until they are due.
 */
import { useState } from "react";

import {
  describeReadFailure,
  PANEL_PAGE_SIZE,
} from "@/lib/campaigns/operation/helpers";
import {
  getSendingStatusCampaignsCampaignIdSendingStatusGet,
  type EmailStructureStep,
  type StepCell,
} from "@/lib/outbox/api";
import {
  deferLabel,
  displayStepStatus,
  formatWhen,
  isPendingStatus,
  outboxStatusBadgeClass,
  statusLabel,
} from "@/lib/outbox/outbox";
import { useAutoRefresh, useLoaded } from "@/lib/outbox/use-outbox";

/** One step cell: status badge, time and the reason it waits, or a dash when not queued. */
function Cell({
  cell,
  step,
}: Readonly<{ cell: StepCell | null; step: EmailStructureStep }>) {
  if (!cell) return <td className="campaign-cell-empty">—</td>;
  const shown = displayStepStatus(step, cell);
  return (
    <td>
      <div className="campaign-step-cell">
        <span className={outboxStatusBadgeClass(shown)}>
          {statusLabel(shown)}
        </span>
        <span className="campaign-cell-time">{formatWhen(cell.when)}</span>
        {cell.defer_reason && (
          <span className="campaign-cell-reason">{deferLabel(cell.defer_reason)}</span>
        )}
      </div>
    </td>
  );
}

/**
 * The server totals, moved to match the rows shown: a first email displayed as "sending" is
 * counted there instead of under planned or scheduled (this page only).
 */
function displayTotals(data: {
  totals: Record<string, number>;
  items: { first_email: StepCell | null }[];
}): Record<string, number> {
  const totals = { ...data.totals };
  for (const { first_email } of data.items) {
    if (!first_email) continue;
    const shown = displayStepStatus("first_email", first_email);
    if (shown === first_email.status) continue;
    totals[first_email.status] = Math.max(0, (totals[first_email.status] ?? 0) - 1);
    totals[shown] = (totals[shown] ?? 0) + 1;
  }
  return Object.fromEntries(Object.entries(totals).filter(([, count]) => count > 0));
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

  const totals = data ? displayTotals(data) : {};
  // Keep refreshing while any email can still change; stops once all are sent/failed/cancelled.
  useAutoRefresh(
    reload,
    Object.entries(totals).some(([status, count]) => count > 0 && isPendingStatus(status)),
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

  const totalEntries = Object.entries(totals);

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
        <span className="campaign-card-meta">Auto-updates every 30s</span>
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
                  <Cell cell={row.first_email} step="first_email" />
                  <Cell cell={row.follow_up_1} step="follow_up_1" />
                  <Cell cell={row.follow_up_2} step="follow_up_2" />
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
