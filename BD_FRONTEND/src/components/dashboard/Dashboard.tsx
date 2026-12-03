"use client";

/**
 * The dashboard: the simple activity page of D-102 (task M5-A10).
 *
 * Needed so a rep starts the day on their own figures and a manager or admin sees team totals.
 * The server decides the scope and counts every figure; this screen only shows what it returns
 * (tiles that lead to detail screens, and replies by category). On desktop, the title and tiles
 * stay visible while the reply table scrolls within the fixed app window. There is no automatic
 * refresh: the Refresh button reloads. Replies stay at zero until reply handling arrives (M6).
 */
import Link from "next/link";

import {
  buildTiles,
  dashboardTitle,
  replyLabel,
  totalReplies,
} from "@/lib/dashboard/dashboard";
import { useDashboardLoaded } from "@/lib/dashboard/use-dashboard";
import { getDashboardNotificationsDashboardGet } from "@/lib/dashboard/api";
import { formatWhen } from "@/lib/outbox/outbox";

/** Loads figures and renders a fixed-window dashboard with scrollable replies on desktop. */
export default function Dashboard() {
  const { data, error, loading, reload } = useDashboardLoaded("dashboard", () =>
    getDashboardNotificationsDashboardGet(),
  );

  if (loading) {
    return (
      <section className="fit-page">
        <p aria-busy="true">Loading the dashboard…</p>
      </section>
    );
  }
  if (error || !data) {
    return (
      <section className="fit-page">
        <h1>Dashboard</h1>
        <p className="notice notice-error" role="alert">
          {error}
        </p>
        <button type="button" className="button button-secondary" onClick={reload}>
          Try again
        </button>
      </section>
    );
  }

  return (
    <section className="fit-page">
      <div className="section-head">
        <h1>{dashboardTitle(data.scope)}</h1>
        <button type="button" className="button button-secondary" onClick={reload}>
          Refresh
        </button>
      </div>
      <p>
        {data.scope === "team"
          ? "Totals across every campaign."
          : "Figures for your own campaigns."}{" "}
        As of {formatWhen(data.as_of)}.
      </p>

      <ul className="dash-grid">
        {buildTiles(data).map((tile) => (
          <li
            key={tile.key}
            className={tile.attention ? "dash-tile dash-tile-attention" : "dash-tile"}
          >
            <span className="dash-value">{tile.value.toLocaleString()}</span>
            <span className="dash-label">
              {tile.href ? <Link href={tile.href}>{tile.label}</Link> : tile.label}
            </span>
            <span className="dash-hint">{tile.hint}</span>
          </li>
        ))}
      </ul>

      <h2>Replies by category</h2>
      {totalReplies(data) === 0 && (
        <p className="notice notice-info">
          No replies yet. Replies appear here once reply handling is switched on (milestone 6).
        </p>
      )}
      <div className="fit-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>Category</th>
              <th>Replies</th>
            </tr>
          </thead>
          <tbody>
            {data.replies.map((item) => (
              <tr key={item.category}>
                <td>{replyLabel(item.category)}</td>
                <td>{item.count.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
