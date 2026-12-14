"use client";

/**
 * The Outbox list: the sending queue with its stored copies (task M5-A8).
 *
 * Filter bar sits in an aligned horizontal card with matched control heights and bottom-aligned
 * Refresh button; queue table sits in an elevated card with nowrap Email/When cells and status pills.
 * T-261: shared PageHeader, Select/TextField for the filters, Button for Refresh and the pager,
 * a skeleton while loading, an empty state with a Clear filters button, and the banded table header.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";

import Button from "@/components/ui/Button";
import EmptyState from "@/components/ui/EmptyState";
import PageHeader from "@/components/ui/PageHeader";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import TextField from "@/components/ui/TextField";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";
import {
  deferLabel,
  formatWhen,
  OUTBOX_PAGE_SIZE,
  outboxStatusBadgeClass,
  queryString,
  statusLabel,
  STATUS_OPTIONS,
  stepLabel,
  STEP_OPTIONS,
  type OutboxFilters,
} from "@/lib/outbox/outbox";
import { useCampaignOptions, useOutboxList } from "@/lib/outbox/use-outbox";

/** Renders the filters, the queue table and the pager for the filters given. */
export default function OutboxList({
  filters,
}: Readonly<{ filters: OutboxFilters }>) {
  const router = useRouter();
  const { data, error, loading, reload } = useOutboxList(filters);
  const campaigns = useCampaignOptions().data?.items ?? [];

  function change(next: Partial<OutboxFilters>) {
    // Any filter change goes back to the first page.
    router.replace(`/outbox${queryString({ ...filters, page: 0, ...next })}`);
  }

  const total = data?.total ?? 0;
  const items = data?.items ?? [];
  const first = filters.page * OUTBOX_PAGE_SIZE;
  return (
    <section className="ui-page">
      <PageHeader
        title="Outbox"
        description="The sending queue. In this version nothing leaves the machine: sent emails are stored here so you can see exactly what a recipient would see."
      />

      <form
        className="card outbox-filter-card"
        onSubmit={(event) => event.preventDefault()}
      >
        <div className="outbox-filter-row">
          <Select
            label="Campaign"
            wrapperClassName="outbox-filter-field"
            value={filters.campaign ?? ""}
            onChange={(event) =>
              change({ campaign: event.target.value || undefined })
            }
          >
            <option value="">All campaigns</option>
            {campaigns.map((campaign) => (
              <option key={campaign.id} value={campaign.id}>
                {campaign.name}
              </option>
            ))}
          </Select>
          <Select
            label="Status"
            wrapperClassName="outbox-filter-field"
            value={filters.status ?? ""}
            onChange={(event) =>
              change({
                status: (event.target.value ||
                  undefined) as OutboxFilters["status"],
              })
            }
          >
            <option value="">Any status</option>
            {STATUS_OPTIONS.map((status) => (
              <option key={status} value={status}>
                {statusLabel(status)}
              </option>
            ))}
          </Select>
          <Select
            label="Email"
            wrapperClassName="outbox-filter-field"
            value={filters.step ?? ""}
            onChange={(event) =>
              change({
                step: (event.target.value ||
                  undefined) as OutboxFilters["step"],
              })
            }
          >
            <option value="">Any email</option>
            {STEP_OPTIONS.map((step) => (
              <option key={step} value={step}>
                {stepLabel(step)}
              </option>
            ))}
          </Select>
          <TextField
            label="From"
            type="date"
            wrapperClassName="outbox-filter-field outbox-filter-date"
            value={filters.dateFrom ?? ""}
            onChange={(event) =>
              change({ dateFrom: event.target.value || undefined })
            }
          />
          <TextField
            label="To"
            type="date"
            wrapperClassName="outbox-filter-field outbox-filter-date"
            value={filters.dateTo ?? ""}
            onChange={(event) =>
              change({ dateTo: event.target.value || undefined })
            }
          />
          <Button className="outbox-refresh-btn" onClick={reload}>
            Refresh
          </Button>
        </div>
      </form>

      {error && (
        <p className="notice notice-error" role="alert">
          {error}{" "}
          <Button size="sm" onClick={reload}>
            Retry
          </Button>
        </p>
      )}
      {loading && <Skeleton label="Loading…" lines={5} />}
      {!loading && !error && items.length === 0 && (
        <div className="card ui-empty-card">
          <EmptyState
            title="No messages match these filters."
            description="Try widening the filters or press Refresh."
            action={
              <Button onClick={() => router.replace("/outbox")}>Clear filters</Button>
            }
          />
        </div>
      )}
      {items.length > 0 && (
        <section className="card ui-table-card" aria-label="Outbox messages">
          <div className="campaign-table-scroll">
            <table className={`data-table ui-data-table ${BANDED_TABLE_CLASS}`}>
              <caption className="visually-hidden">Queued and sent emails</caption>
              <thead>
                <tr>
                  <th scope="col">Recipient</th>
                  <th scope="col">Campaign</th>
                  <th scope="col">Email</th>
                  <th scope="col">Status</th>
                  <th scope="col">When</th>
                  <th scope="col">Why it waits</th>
                  <th scope="col">Tries</th>
                  <th scope="col">Open</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.message_id}>
                    <td className="outbox-recipient-cell">
                      {item.recipient_name}
                      <br />
                      <small className="ui-cell-muted">{item.recipient_address}</small>
                      {item.would_be_blocked_in_real_mode && (
                        <>
                          {" "}
                          <span className="badge badge-warn badge-compact">
                            Would be blocked in real mode
                          </span>
                        </>
                      )}
                    </td>
                    <td>{item.campaign_name}</td>
                    <td className="ui-nowrap">{stepLabel(item.step)}</td>
                    <td>
                      <span className={outboxStatusBadgeClass(item.status)}>
                        {statusLabel(item.status)}
                      </span>
                    </td>
                    <td className="ui-nowrap ui-cell-muted">
                      {formatWhen(
                        item.sent_at ?? item.scheduled_for ?? item.planned_for,
                      )}
                    </td>
                    <td>
                      {item.defer_reason ? deferLabel(item.defer_reason) : "—"}
                      {item.next_retry_at && (
                        <small className="ui-cell-muted">
                          {" "}
                          (retry {formatWhen(item.next_retry_at)})
                        </small>
                      )}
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

          {total > OUTBOX_PAGE_SIZE && (
            <div className="pager">
              <Button
                disabled={filters.page === 0}
                disabledReason="You are on the first page"
                onClick={() =>
                  router.replace(
                    `/outbox${queryString({ ...filters, page: filters.page - 1 })}`,
                  )
                }
              >
                Previous
              </Button>
              <span>
                {first + 1}–{Math.min(first + OUTBOX_PAGE_SIZE, total)} of {total}
              </span>
              <Button
                disabled={first + OUTBOX_PAGE_SIZE >= total}
                disabledReason="You are on the last page"
                onClick={() =>
                  router.replace(
                    `/outbox${queryString({ ...filters, page: filters.page + 1 })}`,
                  )
                }
              >
                Next
              </Button>
            </div>
          )}
        </section>
      )}
    </section>
  );
}
