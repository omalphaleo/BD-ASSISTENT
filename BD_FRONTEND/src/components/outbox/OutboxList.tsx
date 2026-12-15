"use client";

/**
 * The Outbox: email campaign activity, as a status-tabbed, filterable, full-width table with a
 * right-hand email preview (task M5-A8; redesigned in T-253).
 *
 * T-253: header and test-mode banner, status tabs with the real backend counts (one call per tab,
 * page size 1), a filter toolbar (recipient search, campaign, status, date range, Refresh, Export),
 * a shared DataTable with numbered paging, and a preview drawer. Everything shown comes from the
 * existing Outbox endpoints: there is no sender-mailbox field or filter and no "Blocked" status in
 * the API, so neither is shown; the recipient search narrows the page already loaded and Export saves
 * that page as CSV. Status, step and hold-reason wording comes from lib/outbox/outbox.ts.
 */
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";

import OutboxPreviewPanel from "@/components/outbox/OutboxPreviewPanel";
import Button from "@/components/ui/Button";
import DataTable, { type Column } from "@/components/ui/DataTable";
import EmptyState from "@/components/ui/EmptyState";
import PageHeader from "@/components/ui/PageHeader";
import SearchField from "@/components/ui/SearchField";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import Tabs from "@/components/ui/Tabs";
import TestModeBanner from "@/components/ui/TestModeBanner";
import TextField from "@/components/ui/TextField";
import type { OutboxItem } from "@/lib/outbox/api";
import {
  deferLabel,
  formatWhen,
  OUTBOX_PAGE_SIZE,
  outboxStatusBadgeClass,
  queryString,
  statusLabel,
  STATUS_OPTIONS,
  stepLabel,
  type OutboxFilters,
} from "@/lib/outbox/outbox";
import { downloadOutboxCsv } from "@/lib/outbox/outbox-export";
import { useCampaignOptions, useOutboxCounts, useOutboxList } from "@/lib/outbox/use-outbox";
import { useRealSendingEnabled } from "@/lib/use-sending-mode";

/** The status tabs; the ids are real queue statuses ("planned" is the one the page calls Queued). */
const TAB_STATUSES = ["planned", "sent", "failed"] as const;

/** Renders the header, tabs, filters, table, pager and preview for the filters given. */
export default function OutboxList({ filters }: Readonly<{ filters: OutboxFilters }>) {
  const router = useRouter();
  const [refreshKey, setRefreshKey] = useState(0);
  const { data, error, loading, reload } = useOutboxList(filters);
  const counts = useOutboxCounts(filters, refreshKey);
  const campaigns = useCampaignOptions().data?.items ?? [];
  const realSending = useRealSendingEnabled();
  const [search, setSearch] = useState("");
  const [previewId, setPreviewId] = useState<string | null>(null);

  function change(next: Partial<OutboxFilters>) {
    // Any filter change goes back to the first page.
    router.replace(`/outbox${queryString({ ...filters, page: 0, ...next })}`);
  }

  function refresh() {
    reload();
    setRefreshKey((key) => key + 1);
  }

  const total = data?.total ?? 0;
  const items = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const all = data?.items ?? [];
    return needle
      ? all.filter((item) =>
          `${item.recipient_name} ${item.recipient_address}`.toLowerCase().includes(needle),
        )
      : all;
  }, [data, search]);

  const columns: readonly Column<OutboxItem>[] = [
    {
      key: "recipient",
      header: "Recipient",
      cell: (item) => (
        <div className="outbox-recipient-cell">
          <span className="outbox-recipient-name">{item.recipient_name}</span>
          <span className="ui-cell-muted">{item.recipient_address}</span>
          {item.would_be_blocked_in_real_mode && (
            <span className="badge badge-warn badge-compact">Would be blocked in real mode</span>
          )}
        </div>
      ),
    },
    { key: "campaign", header: "Campaign", cell: (item) => item.campaign_name },
    { key: "step", header: "Step", cell: (item) => stepLabel(item.step) },
    {
      key: "status",
      header: "Status",
      cell: (item) => (
        <span className={outboxStatusBadgeClass(item.status)}>{statusLabel(item.status)}</span>
      ),
    },
    {
      key: "when",
      header: "Scheduled / Sent at",
      cell: (item) => (
        <span className="ui-cell-muted">
          {formatWhen(item.sent_at ?? item.scheduled_for ?? item.planned_for)}
        </span>
      ),
    },
    {
      key: "hold",
      header: "Hold reason",
      cell: (item) =>
        item.defer_reason ? (
          <>
            {deferLabel(item.defer_reason)}
            {item.next_retry_at && (
              <small className="ui-cell-muted"> (retry {formatWhen(item.next_retry_at)})</small>
            )}
          </>
        ) : (
          <span className="ui-cell-muted">—</span>
        ),
    },
    { key: "attempts", header: "Attempts", align: "right", cell: (item) => item.attempts },
    {
      key: "preview",
      header: "Preview",
      cell: (item) =>
        item.has_copy ? (
          <button
            type="button"
            className="outbox-preview-button"
            aria-label={`Preview email to ${item.recipient_name}`}
            aria-haspopup="dialog"
            onClick={() => setPreviewId(item.message_id)}
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z" />
              <circle cx="12" cy="12" r="3" />
            </svg>
          </button>
        ) : (
          <span className="ui-cell-muted">—</span>
        ),
    },
  ];

  const tabCount = (id: "all" | (typeof TAB_STATUSES)[number]) => counts[id] ?? undefined;
  return (
    <section className="ui-page outbox-page">
      <PageHeader title="Outbox" description="Monitor scheduled, sent, and held campaign emails." />
      <TestModeBanner testMode={realSending === null ? null : !realSending} />

      <Tabs
        variant="pressed"
        label="Filter by status"
        activeId={filters.status && TAB_STATUSES.some((s) => s === filters.status) ? filters.status : filters.status ? "" : "all"}
        tabs={[
          { id: "all", label: "All Activity", badge: tabCount("all") },
          { id: "planned", label: statusLabel("planned"), badge: tabCount("planned") },
          { id: "sent", label: statusLabel("sent"), badge: tabCount("sent") },
          { id: "failed", label: statusLabel("failed"), badge: tabCount("failed") },
        ]}
        onSelect={(id) =>
          change({ status: id === "all" ? undefined : (id as OutboxFilters["status"]) })
        }
      />

      <form className="card outbox-toolbar" onSubmit={(event) => event.preventDefault()}>
        <div className="outbox-toolbar-search">
          <SearchField
            label="Search recipient"
            hideLabel
            placeholder="Search recipient name or email"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <Select
          label="Campaign"
          wrapperClassName="outbox-filter-field"
          value={filters.campaign ?? ""}
          onChange={(event) => change({ campaign: event.target.value || undefined })}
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
            change({ status: (event.target.value || undefined) as OutboxFilters["status"] })
          }
        >
          <option value="">Any status</option>
          {STATUS_OPTIONS.map((status) => (
            <option key={status} value={status}>
              {statusLabel(status)}
            </option>
          ))}
        </Select>
        <TextField
          label="From"
          type="date"
          wrapperClassName="outbox-filter-field outbox-filter-date"
          value={filters.dateFrom ?? ""}
          onChange={(event) => change({ dateFrom: event.target.value || undefined })}
        />
        <TextField
          label="To"
          type="date"
          wrapperClassName="outbox-filter-field outbox-filter-date"
          value={filters.dateTo ?? ""}
          onChange={(event) => change({ dateTo: event.target.value || undefined })}
        />
        <div className="outbox-toolbar-actions">
          <Button onClick={refresh}>Refresh</Button>
          <Button disabled={items.length === 0} onClick={() => downloadOutboxCsv(items)}>
            Export
          </Button>
        </div>
      </form>

      {error && (
        <p className="notice notice-error" role="alert">
          {error}{" "}
          <Button size="sm" onClick={refresh}>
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
            action={<Button onClick={() => router.replace("/outbox")}>Clear filters</Button>}
          />
        </div>
      )}
      {items.length > 0 && (
        <div className="card ui-table-card outbox-table-card">
          <DataTable
            caption="Queued and sent emails"
            columns={columns}
            rows={items}
            rowId={(item) => item.message_id}
            noun={["email", "emails"]}
            hideCount
            pagination={{
              page: filters.page + 1,
              pageSize: OUTBOX_PAGE_SIZE,
              total,
              onPageChange: (page) =>
                router.replace(`/outbox${queryString({ ...filters, page: page - 1 })}`),
              variant: "numbered",
            }}
          />
        </div>
      )}
      {previewId && <OutboxPreviewPanel messageId={previewId} onClose={() => setPreviewId(null)} />}
    </section>
  );
}
