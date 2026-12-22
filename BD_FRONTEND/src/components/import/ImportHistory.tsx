"use client";

/**
 * "Upload history" table on the Import > Upload tab (T-175).
 *
 * Needed so users can see earlier uploads, their state and the stored outcome counts, and open
 * one to continue or review it. It only calls the generated `GET /imports` function; which
 * imports a user sees is decided by the server (reps: own, admins: all). Reloads
 * whenever `refreshKey` changes, which the host bumps after a successful upload.
 */
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import "@/lib/api-client";
import { listImportsImportsGet } from "@/lib/api/sdk.gen";
import type { ImportHistoryItem, ImportStatus } from "@/lib/api/types.gen";
import { formatDateTimeIST } from "@/lib/datetime";
import { errorMessage } from "@/lib/import/errors";
import { statusText } from "@/lib/import/progress";

const HISTORY_PAGE_SIZE = 50;
const EMPTY_TEXT = "No files uploaded yet";

type Loaded = { items: ImportHistoryItem[]; total: number } | { error: string };

/** Badge colour class for a status: completed green, failed red, in-flight amber, else grey. */
function badgeClass(status: ImportStatus): string {
  if (status === "completed") return "badge badge-ok";
  if (status === "failed") return "badge badge-danger";
  if (status === "processing") return "badge badge-warn";
  return "badge";
}

/** "1,200 rows" plus the stored counts; counts are null until the import was processed. */
function summary(item: ImportHistoryItem) {
  const parts = [`${item.row_count.toLocaleString()} rows`];
  if (item.imported !== null) parts.push(`${item.imported.toLocaleString()} imported`);
  if (item.quarantined !== null) parts.push(`${item.quarantined.toLocaleString()} quarantined`);
  if (item.duplicates_found !== null) {
    parts.push(`${item.duplicates_found.toLocaleString()} duplicates`);
  }
  return parts.join(" · ");
}

/** Renders the history table, its empty state and load errors. */
export default function ImportHistory({
  refreshKey = 0,
  highlightId = null,
}: Readonly<{ refreshKey?: number; highlightId?: string | null }>) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const highlightRef = useRef<HTMLTableRowElement>(null);

  // T-636: bring the freshly uploaded row into view once it is in the table.
  useEffect(() => {
    if (highlightId && loaded && "items" in loaded) {
      highlightRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
    }
  }, [highlightId, loaded]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await listImportsImportsGet({ query: { limit: HISTORY_PAGE_SIZE } });
      if (cancelled) return;
      setLoaded(
        result.data
          ? { items: result.data.items, total: result.data.total }
          : { error: errorMessage(result.error, result.response) },
      );
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  return (
    <section aria-labelledby="import-history-title" className="import-history">
      <h2 id="import-history-title">Upload history</h2>
      {loaded === null && <p className="muted">Loading…</p>}
      {loaded && "error" in loaded && (
        <p className="notice notice-error" role="alert">
          {loaded.error}
        </p>
      )}
      {loaded && "items" in loaded && loaded.items.length === 0 && (
        <p className="notice">{EMPTY_TEXT}</p>
      )}
      {loaded && "items" in loaded && loaded.items.length > 0 && (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>File name</th>
                <th>Uploaded at</th>
                <th>Summary</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {loaded.items.map((item) => (
                <tr
                  key={item.id}
                  ref={item.id === highlightId ? highlightRef : undefined}
                  className={item.id === highlightId ? "import-row-new" : undefined}
                >
                  <td>
                    <Link href={`/leads/import/${item.id}`}>{item.filename}</Link>
                    {item.id === highlightId && <span className="badge badge-ok import-new-badge">New</span>}
                    {item.worksheet && <div className="muted">Sheet: {item.worksheet}</div>}
                  </td>
                  <td>{formatDateTimeIST(item.created_at)}</td>
                  <td>{summary(item)}</td>
                  <td>
                    <span className={badgeClass(item.status)}>{statusText(item.status)}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {loaded && "items" in loaded && loaded.total > loaded.items.length && (
        <p className="muted">
          Showing the newest {loaded.items.length} of {loaded.total} uploads.
        </p>
      )}
    </section>
  );
}
