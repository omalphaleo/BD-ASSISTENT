"use client";

/**
 * The sending history of a campaign (task M5-A8, decision 3 of the plan).
 *
 * Needed so the rep sees every queue row of the campaign, newest first (status, time, why it
 * waits, tries), reusing the Outbox list endpoint filtered to this campaign. Sent rows open the
 * email; "Open in Outbox" goes to the full Outbox for the campaign.
 */
import Link from "next/link";
import { useState } from "react";

import {
  describeReadFailure,
  PANEL_PAGE_SIZE,
} from "@/lib/campaigns/operation/helpers";
import { listOutboxOutboxGet } from "@/lib/outbox/api";
import {
  deferLabel,
  formatWhen,
  statusLabel,
  stepLabel,
} from "@/lib/outbox/outbox";
import { useLoaded } from "@/lib/outbox/use-outbox";

/** Renders one page of the campaign's queue rows; `refreshKey` changes when its state changed. */
export default function HistoryTable({
  campaignId,
  refreshKey,
}: Readonly<{ campaignId: string; refreshKey: number }>) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading } = useLoaded(
    `history:${campaignId}:${refreshKey}:${offset}`,
    () =>
      listOutboxOutboxGet({
        query: { campaign_id: campaignId, limit: PANEL_PAGE_SIZE, offset },
      }),
  );

  if (loading) return <p aria-live="polite">Loading the history…</p>;
  if (!data) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? describeReadFailure(undefined)}
      </p>
    );
  }
  return (
    <div>
      <h3>Sending history</h3>
      <p>
        <Link href={`/outbox?campaign=${campaignId}`}>Open in Outbox</Link>
      </p>
      {data.items.length === 0 && <p>Nothing has been queued yet.</p>}
      {data.items.length > 0 && (
        <table className="data-table">
          <caption className="visually-hidden">
            Queue rows of this campaign
          </caption>
          <thead>
            <tr>
              <th scope="col">Recipient</th>
              <th scope="col">Email</th>
              <th scope="col">Status</th>
              <th scope="col">When</th>
              <th scope="col">Why it waits</th>
              <th scope="col">Tries</th>
              <th scope="col">Open</th>
            </tr>
          </thead>
          <tbody>
            {data.items.map((item) => (
              <tr key={item.message_id}>
                <td>{item.recipient_name}</td>
                <td>{stepLabel(item.step)}</td>
                <td>{statusLabel(item.status)}</td>
                <td>
                  {formatWhen(
                    item.sent_at ?? item.scheduled_for ?? item.planned_for,
                  )}
                </td>
                <td>
                  {item.defer_reason ? deferLabel(item.defer_reason) : "—"}
                </td>
                <td>{item.attempts}</td>
                <td>
                  {item.has_copy ? (
                    <Link href={`/outbox/${item.message_id}`}>Open</Link>
                  ) : (
                    "—"
                  )}
                </td>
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
