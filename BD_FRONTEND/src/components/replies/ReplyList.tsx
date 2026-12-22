"use client";

/**
 * The Replies list: every classified reply the signed-in user may see (task M6-B6).
 *
 * Needed so a rep opens one screen each day, sees which prospects answered, which replies still
 * need handling or a label, and opens one. Filters and the page live in the address bar (like the
 * Outbox) so a link such as /replies?status=open can be shared. It reuses the Outbox filter-card
 * styles and shared UI parts; the server decides which replies appear (D-095), so this screen
 * holds no rule and only displays what the API returns. A click anywhere in a row opens the reply,
 * like its subject link, which stays the keyboard way in.
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import type { MouseEvent } from "react";

import Button from "@/components/ui/Button";
import Checkbox from "@/components/ui/Checkbox";
import EmptyState from "@/components/ui/EmptyState";
import PageHeader from "@/components/ui/PageHeader";
import Skeleton from "@/components/ui/Skeleton";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";
import {
  CATEGORY_OPTIONS,
  categoryBadgeClass,
  categoryLabel,
  formatWhen,
  queryString,
  replyState,
  REPLIES_PAGE_SIZE,
  type HandledFilter,
  type ReplyFilters,
} from "@/lib/replies/replies";
import { useReplyCampaignOptions, useReplyList } from "@/lib/replies/use-replies";
import type { ReplyCategory } from "@/lib/replies/api";

/** Controls inside a row that keep their own click, so it never also opens the reply. */
const ROW_CONTROLS = "a, button, input, select, textarea, label";

/** The page of one reply: where both the subject link and a row click go. */
function replyHref(replyId: string): string {
  return `/replies/${replyId}`;
}

/** Renders the filters, the replies table and the pager for the filters given. */
export default function ReplyList({ filters }: Readonly<{ filters: ReplyFilters }>) {
  const router = useRouter();
  const { data, error, loading, reload } = useReplyList(filters);
  const campaigns = useReplyCampaignOptions().data?.items ?? [];

  function change(next: Partial<ReplyFilters>) {
    // Any filter change goes back to the first page.
    router.replace(`/replies${queryString({ ...filters, page: 0, ...next })}`);
  }

  /**
   * Opens the reply for a plain click on its row. Ignored: clicks on a control, clicks with a
   * modifier key, and the click that ends a text selection (for example copying the address).
   */
  function openFromRow(event: MouseEvent<HTMLTableRowElement>, replyId: string) {
    if ((event.target as Element).closest(ROW_CONTROLS)) return;
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    if (window.getSelection()?.toString()) return;
    router.push(replyHref(replyId));
  }

  const total = data?.total ?? 0;
  const items = data?.items ?? [];
  const first = filters.page * REPLIES_PAGE_SIZE;
  return (
    <section className="ui-page">
      <PageHeader
        title="Inbox"
        description="Prospect replies to your emails. Answer in Outlook, then mark the reply handled here."
      />

      <form className="toolbar outbox-toolbar" aria-label="Filter replies" onSubmit={(event) => event.preventDefault()}>
        <label className="field filter-campaign">
          <span>Campaign</span>
          <select
            value={filters.campaign ?? ""}
            onChange={(event) => change({ campaign: event.target.value || undefined })}
          >
            <option value="">All campaigns</option>
            {campaigns.map((campaign) => (
              <option key={campaign.id} value={campaign.id}>
                {campaign.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field filter-select">
          <span>Category</span>
          <select
            value={filters.category ?? ""}
            onChange={(event) =>
              change({ category: (event.target.value || undefined) as ReplyCategory | undefined })
            }
          >
            <option value="">Any category</option>
            {CATEGORY_OPTIONS.map((category) => (
              <option key={category} value={category}>
                {categoryLabel(category)}
              </option>
            ))}
          </select>
        </label>
        <label className="field filter-select">
          <span>Status</span>
          <select
            value={filters.status ?? ""}
            onChange={(event) =>
              change({ status: (event.target.value || undefined) as HandledFilter | undefined })
            }
          >
            <option value="">All</option>
            <option value="open">Not handled</option>
            <option value="handled">Handled</option>
          </select>
        </label>
        <Checkbox
          checked={filters.needsLabel}
          onChange={(event) => change({ needsLabel: event.target.checked })}
        >
          Needs a label
        </Checkbox>
        <div className="outbox-toolbar-actions">
          <Button onClick={reload}>Refresh</Button>
        </div>
      </form>

      {error && (
        <p className="notice notice-error" role="alert">
          {error}{" "}
          <Button onClick={reload}>
            Retry
          </Button>
        </p>
      )}
      {loading && <Skeleton label="Loading…" lines={5} />}
      {!loading && !error && items.length === 0 && (
        <div className="card ui-empty-card">
          <EmptyState
            title="No replies match these filters."
            description="Try widening the filters or press Refresh."
            action={<Button onClick={() => router.replace("/replies")}>Clear filters</Button>}
          />
        </div>
      )}
      {items.length > 0 && (
        <section className="card ui-table-card" aria-label="Replies">
          <div className="campaign-table-scroll">
            <table className={`data-table ui-data-table ${BANDED_TABLE_CLASS}`}>
              <caption className="visually-hidden">Replies from prospects</caption>
              <thead>
                <tr>
                  <th scope="col">Lead</th>
                  <th scope="col">Subject</th>
                  <th scope="col">Campaign</th>
                  <th scope="col">Category</th>
                  <th scope="col">Received</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => {
                  const state = replyState(item);
                  return (
                    <tr
                      key={item.reply_id}
                      className="reply-row"
                      onClick={(event) => openFromRow(event, item.reply_id)}
                    >
                      <td className="outbox-recipient-cell">
                        {item.lead_name}
                        <br />
                        <small className="ui-cell-muted">{item.from_address}</small>
                      </td>
                      <td>
                        <Link className="campaign-table-link" href={replyHref(item.reply_id)}>
                          {item.subject || "(no subject)"}
                        </Link>
                        {item.is_simulated && (
                          <>
                            {" "}
                            <span className="badge badge-info badge-compact">Simulated</span>
                          </>
                        )}
                      </td>
                      <td>{item.campaign_name}</td>
                      <td>
                        <span className={categoryBadgeClass(item.category)}>
                          {categoryLabel(item.category)}
                        </span>
                      </td>
                      <td className="ui-nowrap ui-cell-muted">{formatWhen(item.received_at)}</td>
                      <td>
                        <span className={state.badgeClass}>{state.label}</span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {total > REPLIES_PAGE_SIZE && (
            <div className="pager">
              <Button
                disabled={filters.page === 0}
                disabledReason="You are on the first page"
                onClick={() =>
                  router.replace(`/replies${queryString({ ...filters, page: filters.page - 1 })}`)
                }
              >
                Previous
              </Button>
              <span>
                {first + 1}–{Math.min(first + REPLIES_PAGE_SIZE, total)} of {total}
              </span>
              <Button
                disabled={first + REPLIES_PAGE_SIZE >= total}
                disabledReason="You are on the last page"
                onClick={() =>
                  router.replace(`/replies${queryString({ ...filters, page: filters.page + 1 })}`)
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
