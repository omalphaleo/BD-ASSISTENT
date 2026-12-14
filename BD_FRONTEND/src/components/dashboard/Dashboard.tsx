"use client";

/**
 * The dashboard: the simple activity page of D-102 (task M5-A10), on the shared components.
 *
 * Needed so a rep starts the day on their own figures and a manager or admin sees team totals.
 * The server decides the scope and counts every figure; this screen only shows what it returns:
 * five stat cards that each link to their detail screen, and replies by category. Refresh reloads
 * (no polling) and keeps the old figures visible meanwhile. A failed load shows an error with Retry,
 * never zeros. The test-mode banner reads the real sending setting (unknown = nothing shown).
 */
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import DataTable from "@/components/ui/DataTable";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import PageContainer from "@/components/ui/PageContainer";
import PageHeader from "@/components/ui/PageHeader";
import Skeleton from "@/components/ui/Skeleton";
import StatCard from "@/components/ui/StatCard";
import TestModeBanner from "@/components/ui/TestModeBanner";
import { getDashboardNotificationsDashboardGet } from "@/lib/dashboard/api";
import {
  buildTiles,
  dashboardSubtitle,
  replyLabel,
  totalReplies,
} from "@/lib/dashboard/dashboard";
import { useDashboardLoaded } from "@/lib/dashboard/use-dashboard";
import { formatWhen } from "@/lib/outbox/outbox";
import { useRealSendingEnabled } from "@/lib/use-sending-mode";

const REPLY_COLUMNS = [
  { key: "category", header: "Category", cell: (r: { category: string }) => replyLabel(r.category) },
  {
    key: "count",
    header: "Replies",
    align: "right" as const,
    cell: (r: { count: number }) => r.count.toLocaleString("en-US"),
  },
];

/** Loads the figures and renders the header, the cards and the replies section. */
export default function Dashboard() {
  const { data, error, loading, refreshing, reload } = useDashboardLoaded("dashboard", () =>
    getDashboardNotificationsDashboardGet(),
  );
  const realSending = useRealSendingEnabled();
  const banner = <TestModeBanner testMode={realSending === null ? null : !realSending} />;

  if (loading) {
    return (
      <PageContainer>
        <PageHeader title="Dashboard" />
        {banner}
        <div className="dash-grid" aria-busy="true">
          {[0, 1, 2, 3, 4].map((index) => (
            <Skeleton key={index} lines={3} label={index === 0 ? "Loading the dashboard…" : ""} />
          ))}
        </div>
        <h2>Replies by category</h2>
        <Skeleton lines={4} label="Loading replies…" />
      </PageContainer>
    );
  }
  if (error || !data) {
    return (
      <PageContainer>
        <PageHeader title="Dashboard" />
        {banner}
        <ErrorState title="Couldn't load dashboard data" message={error ?? undefined} onRetry={reload} />
      </PageContainer>
    );
  }

  return (
    <PageContainer>
      <PageHeader
        title="Dashboard"
        description={dashboardSubtitle(data.scope)}
        actions={
          <>
            <span className="dash-updated">Updated {formatWhen(data.as_of)}</span>
            <Button variant="secondary" loading={refreshing} disabled={refreshing} onClick={reload}>
              Refresh
            </Button>
          </>
        }
      />
      {banner}

      <div className="dash-grid">
        {buildTiles(data).map((tile) => (
          <StatCard
            key={tile.key}
            label={tile.label}
            value={tile.value}
            hint={tile.hint}
            href={tile.href}
            badge={
              tile.badge && (
                <Badge tone="warning">
                  {tile.badgeIcon && <span aria-hidden="true" className="badge-icon">⚠</span>}
                  {tile.badge}
                </Badge>
              )
            }
          />
        ))}
      </div>

      <h2>Replies by category</h2>
      {totalReplies(data) === 0 ? (
        <EmptyState
          title="No replies yet"
          description="Replies appear here when reply tracking is on."
        />
      ) : (
        <DataTable
          caption="Replies by category"
          columns={REPLY_COLUMNS}
          rows={data.replies}
          rowId={(r) => r.category}
        />
      )}
    </PageContainer>
  );
}
