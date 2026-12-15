"use client";

/**
 * The live job queue of the execution monitor: filter tabs and one row per email.
 *
 * Needed so the rep can watch each email move from queued to sent, see which are paused or
 * failed, and open an unsent email to inspect or edit it. The server filters and orders the rows
 * and says which are editable (`editable`); this component only displays them.
 */
import type { ReactNode } from "react";

import { formatWhen } from "@/lib/outbox/outbox";
import type { QueueFilter, QueueResponse } from "@/lib/monitor/api";
import {
  displayStatuses,
  nextCountdownIndex,
  queueCountdown,
  messageBadgeClass,
  messageStatusLabel,
  QUEUE_PAGE_SIZE,
  QUEUE_TABS,
} from "@/lib/monitor/monitor";
import Button from "@/components/ui/Button";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";
import Tabs from "@/components/ui/Tabs";

type Props = Readonly<{
  queue: QueueResponse | null;
  filter: QueueFilter;
  page: number;
  onFilter: (filter: QueueFilter) => void;
  onPage: (page: number) => void;
  onOpen: (messageId: string) => void;
  /** The server's clock now; a scheduled email that is due reads "Sending", not "Queued". */
  serverNowMs: number;
  /**
   * The pause-review tabs after the queue filters (T-367): "Pending Approval" and, once an admin
   * approved something, "Approved Changes". They show the pause review, not a server filter.
   */
  reviewTabs: ReadonlyArray<
    Readonly<{
      /** Stable id for the shared Tabs bar. */
      id: string;
      label: string;
      count: number;
      active: boolean;
      onSelect: () => void;
    }>
  >;
  /** What the open review tab shows; null while a queue filter is open. */
  reviewContent: ReactNode;
}>;

export default function QueueTable({
  queue,
  filter,
  page,
  onFilter,
  onPage,
  onOpen,
  serverNowMs,
  reviewTabs,
  reviewContent,
}: Props) {
  const reviewOpen = reviewTabs.some((tab) => tab.active);
  const total = queue?.total ?? 0;
  const statuses = displayStatuses(queue?.items ?? [], serverNowMs);
  const countdownRow = nextCountdownIndex(
    queue?.items ?? [],
    statuses,
    serverNowMs,
  );
  return (
    <section className="card campaign-table-card" aria-label="Job queue">
      <h2 className="campaign-card-title">Job queue</h2>
      <Tabs
        variant="tablist"
        label="Filter the job queue" look="filter"
        activeId={reviewTabs.find((tab) => tab.active)?.id ?? filter}
        tabs={[
          ...QUEUE_TABS.map((tab) => ({ id: tab.value, label: tab.label })),
          // The pause-review tabs (T-367) show a count badge and are not a server filter.
          ...reviewTabs.map((tab) => ({ id: tab.id, label: tab.label, badge: tab.count })),
        ]}
        onSelect={(id) => {
          const review = reviewTabs.find((tab) => tab.id === id);
          if (review) review.onSelect();
          else onFilter(QUEUE_TABS.find((tab) => tab.value === id)!.value);
        }}
      />

      {reviewOpen && reviewContent}

      {!reviewOpen && queue === null && (
        <p aria-live="polite">Loading the queue…</p>
      )}
      {!reviewOpen && queue !== null && queue.items.length === 0 && (
        <p className="campaign-empty-note">No emails in this view.</p>
      )}
      {!reviewOpen && queue !== null && queue.items.length > 0 && (
        <div className="campaign-table-scroll">
          <table className={`data-table ${BANDED_TABLE_CLASS}`}>
            <caption className="visually-hidden">
              Emails of this campaign
            </caption>
            <thead>
              <tr>
                <th scope="col">Recipient</th>
                <th scope="col">Subject</th>
                <th scope="col">Status</th>
                <th scope="col">Scheduled / sent</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {queue.items.map((row, index) => (
                <tr key={row.message_id}>
                  <td>
                    <span className="campaign-cell-primary">
                      {row.recipient_name}
                    </span>
                    <br />
                    <span className="monitor-muted">
                      {row.recipient_address}
                    </span>
                  </td>
                  <td className="monitor-subject">{row.subject ?? "—"}</td>
                  <td>
                    <span className={messageBadgeClass(statuses[index])}>
                      {messageStatusLabel(statuses[index])}
                    </span>
                    {/* Live countdown for the next email only; at zero it reads Sending. */}
                    {(() => {
                      const seconds =
                        index === countdownRow
                          ? queueCountdown(row, statuses[index], serverNowMs)
                          : null;
                      return seconds === null ? null : (
                        <span className="monitor-muted">
                          {" "}
                          sends in {seconds}s
                        </span>
                      );
                    })()}
                  </td>
                  <td className="campaign-cell-time">{formatWhen(row.when)}</td>
                  <td>
                    <button
                      className="button button-secondary monitor-row-action"
                      type="button"
                      onClick={() => onOpen(row.message_id)}
                    >
                      {row.editable ? "Inspect / Edit" : "Inspect"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!reviewOpen && total > QUEUE_PAGE_SIZE && (
        <div className="pager">
          <Button
            disabled={page === 0}
            onClick={() => onPage(page - 1)}
          >
            Previous
          </Button>
          <span>
            {page * QUEUE_PAGE_SIZE + 1}–
            {Math.min((page + 1) * QUEUE_PAGE_SIZE, total)} of {total}
          </span>
          <Button
            disabled={(page + 1) * QUEUE_PAGE_SIZE >= total}
            onClick={() => onPage(page + 1)}
          >
            Next
          </Button>
        </div>
      )}
    </section>
  );
}
