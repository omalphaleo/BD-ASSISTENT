"use client";

/**
 * The Outbox list: the sending queue with its stored copies (task M5-A8).
 *
 * Filter bar sits in an aligned horizontal card with matched control heights and bottom-aligned
 * Refresh button; queue table sits in an elevated card with nowrap Email/When cells and status pills.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";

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
      <header className="card ui-page-header">
        <div className="ui-page-header-info">
          <h1 className="ui-page-title">Outbox</h1>
          <p className="ui-page-subtitle">
            The sending queue. In this version nothing leaves the machine: sent
            emails are stored here so you can see exactly what a recipient would
            see.
          </p>
        </div>
      </header>

      <form
        className="card outbox-filter-card"
        onSubmit={(event) => event.preventDefault()}
      >
        <div className="outbox-filter-row">
          <label className="field outbox-filter-field">
            <span>Campaign</span>
            <select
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
            </select>
          </label>
          <label className="field outbox-filter-field">
            <span>Status</span>
            <select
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
            </select>
          </label>
          <label className="field outbox-filter-field">
            <span>Email</span>
            <select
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
            </select>
          </label>
          <label className="field outbox-filter-field outbox-filter-date">
            <span>From</span>
            <input
              type="date"
              value={filters.dateFrom ?? ""}
              onChange={(event) =>
                change({ dateFrom: event.target.value || undefined })
              }
            />
          </label>
          <label className="field outbox-filter-field outbox-filter-date">
            <span>To</span>
            <input
              type="date"
              value={filters.dateTo ?? ""}
              onChange={(event) =>
                change({ dateTo: event.target.value || undefined })
              }
            />
          </label>
          <button
            className="button button-secondary outbox-refresh-btn"
            type="button"
            onClick={reload}
          >
            Refresh
          </button>
        </div>
      </form>

      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && !error && items.length === 0 && (
        <div className="card ui-empty-card">
          <p className="ui-empty-text">No messages match these filters.</p>
        </div>
      )}
      {items.length > 0 && (
        <section className="card ui-table-card" aria-label="Outbox messages">
          <div className="campaign-table-scroll">
            <table className="data-table ui-data-table">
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
              <button
                className="button button-secondary"
                type="button"
                disabled={filters.page === 0}
                onClick={() =>
                  router.replace(
                    `/outbox${queryString({ ...filters, page: filters.page - 1 })}`,
                  )
                }
              >
                Previous
              </button>
              <span>
                {first + 1}–{Math.min(first + OUTBOX_PAGE_SIZE, total)} of {total}
              </span>
              <button
                className="button button-secondary"
                type="button"
                disabled={first + OUTBOX_PAGE_SIZE >= total}
                onClick={() =>
                  router.replace(
                    `/outbox${queryString({ ...filters, page: filters.page + 1 })}`,
                  )
                }
              >
                Next
              </button>
            </div>
          )}
        </section>
      )}
    </section>
  );
}
