"use client";

/**
 * The Outbox list: the sending queue with its stored copies (task M5-A8).
 *
 * Needed so a rep follows what is queued, why a message waits and what was sent, and managers
 * and admins can read every campaign. The filters and the page live in the address bar (so a
 * link or the Back button restores them); the server decides who sees what (a rep sees own
 * campaigns). There is no automatic refresh: the Refresh button reloads. The "would be blocked in
 * real mode" badge only shows what the test-recipient rule (D-081) would do; it changes nothing.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";

import {
  deferLabel,
  formatWhen,
  OUTBOX_PAGE_SIZE,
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
    <section>
      <h1>Outbox</h1>
      <p>
        The sending queue. In this version nothing leaves the machine: sent
        emails are stored here so you can see exactly what a recipient would
        see.
      </p>

      <form
        className="row-actions"
        onSubmit={(event) => event.preventDefault()}
      >
        <label className="field">
          Campaign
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
        <label className="field">
          Status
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
        <label className="field">
          Email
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
        <label className="field">
          From
          <input
            type="date"
            value={filters.dateFrom ?? ""}
            onChange={(event) =>
              change({ dateFrom: event.target.value || undefined })
            }
          />
        </label>
        <label className="field">
          To
          <input
            type="date"
            value={filters.dateTo ?? ""}
            onChange={(event) =>
              change({ dateTo: event.target.value || undefined })
            }
          />
        </label>
        <button
          className="button button-secondary"
          type="button"
          onClick={reload}
        >
          Refresh
        </button>
      </form>

      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && !error && items.length === 0 && (
        <p>No messages match these filters.</p>
      )}
      {items.length > 0 && (
        <table className="data-table">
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
                <td>
                  {item.recipient_name}
                  <br />
                  <small>{item.recipient_address}</small>
                  {item.would_be_blocked_in_real_mode && (
                    <>
                      <br />
                      <span className="badge">
                        Would be blocked in real mode
                      </span>
                    </>
                  )}
                </td>
                <td>{item.campaign_name}</td>
                <td>{stepLabel(item.step)}</td>
                <td>{statusLabel(item.status)}</td>
                <td>
                  {formatWhen(
                    item.sent_at ?? item.scheduled_for ?? item.planned_for,
                  )}
                </td>
                <td>
                  {item.defer_reason ? deferLabel(item.defer_reason) : "—"}
                  {item.next_retry_at && (
                    <small> (retry {formatWhen(item.next_retry_at)})</small>
                  )}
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
  );
}
