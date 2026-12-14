"use client";

/**
 * The sending history of a campaign (task M5-A8, decision 3 of the plan).
 *
 * Wrapped in an elevated card with "Open in Outbox" aligned right in the header and color-coded
 * status pills in the STATUS column.
 */
import Link from "next/link";
import { useState } from "react";

import {
  describeReadFailure,
  PANEL_PAGE_SIZE,
} from "@/lib/campaigns/operation/helpers";
import { listOutboxOutboxGet, type EmailStructureStep } from "@/lib/outbox/api";
import {
  deferLabel,
  displayStepStatus,
  formatWhen,
  isPendingStatus,
  outboxStatusBadgeClass,
  statusLabel,
  stepLabel,
} from "@/lib/outbox/outbox";
import { useAutoRefresh, useLoaded } from "@/lib/outbox/use-outbox";
import Button from "@/components/ui/Button";
import ButtonLink from "@/components/ui/ButtonLink";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";

/** The status shown for a queue row: a due first email reads "sending" (see displayStepStatus). */
function shownStatus(item: {
  step: string;
  status: string;
  scheduled_for?: string | null;
  planned_for?: string | null;
}): string {
  return displayStepStatus(item.step as EmailStructureStep, {
    status: item.status,
    when: item.scheduled_for ?? item.planned_for,
  });
}

/** Renders one page of the campaign's queue rows; `refreshKey` changes when its state changed. */
export default function HistoryTable({
  campaignId,
  refreshKey,
}: Readonly<{ campaignId: string; refreshKey: number }>) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useLoaded(
    `history:${campaignId}:${refreshKey}:${offset}`,
    () =>
      listOutboxOutboxGet({
        query: { campaign_id: campaignId, limit: PANEL_PAGE_SIZE, offset },
      }),
  );

  useAutoRefresh(
    reload,
    (data?.items ?? []).some((item) => isPendingStatus(item.status)),
  );

  if (loading) {
    return (
      <section className="card campaign-table-card" aria-label="Sending history">
        <p aria-live="polite">Loading the history…</p>
      </section>
    );
  }
  if (!data) {
    return (
      <section className="card campaign-table-card" aria-label="Sending history">
        <p className="notice notice-error" role="alert">
          {error ?? describeReadFailure(undefined)}
        </p>
      </section>
    );
  }
  return (
    <section className="card campaign-table-card" aria-label="Sending history">
      <div className="campaign-card-head">
        <h3 className="campaign-card-title">Sending history</h3>
        <ButtonLink
          href={`/outbox?campaign=${campaignId}`}
        >
          Open in Outbox
        </ButtonLink>
      </div>

      {data.items.length === 0 && (
        <p className="campaign-empty-note">Nothing has been queued yet.</p>
      )}
      {data.items.length > 0 && (
        <div className="campaign-table-scroll">
          <table className={`data-table ${BANDED_TABLE_CLASS}`}>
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
                  <td className="campaign-cell-primary">{item.recipient_name}</td>
                  <td>{stepLabel(item.step)}</td>
                  <td>
                    <span className={outboxStatusBadgeClass(shownStatus(item))}>
                      {statusLabel(shownStatus(item))}
                    </span>
                  </td>
                  <td className="campaign-cell-time">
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
                      <Link
                        className="campaign-table-link"
                        href={`/outbox/${item.message_id}`}
                      >
                        Open
                      </Link>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data.total > PANEL_PAGE_SIZE && (
        <div className="pager">
          <Button
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PANEL_PAGE_SIZE))}
          >
            Previous
          </Button>
          <span>
            {offset + 1}–{Math.min(offset + PANEL_PAGE_SIZE, data.total)} of{" "}
            {data.total}
          </span>
          <Button
            disabled={offset + PANEL_PAGE_SIZE >= data.total}
            onClick={() => setOffset(offset + PANEL_PAGE_SIZE)}
          >
            Next
          </Button>
        </div>
      )}
    </section>
  );
}
