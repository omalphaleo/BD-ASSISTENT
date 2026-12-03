"use client";

/**
 * Progress and result view of a running or finished import (task M2-A4 UI; D-050, D-075).
 *
 * Needed so the uploader sees how far a large import is instead of a frozen page. It asks the
 * server for the counters every few seconds until the import is finished and shows them as the
 * server reports them (nothing is calculated here). A completed import can show the assigned-lead
 * summary to admins; the separate unmatched-owner assignment panel remains independently gated.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import "@/lib/api-client";
import { getImportProgressImportsImportIdProgressGet } from "@/lib/api/sdk.gen";
import type { ImportProgressResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import { POLL_INTERVAL_MS, statusText } from "@/lib/import/progress";

import AssignedLeadsPanel from "@/components/import/AssignedLeadsPanel";
import StatGrid from "@/components/import/StatGrid";
import UnmatchedOwnersPanel from "@/components/import/UnmatchedOwnersPanel";

type Props = Readonly<{ importId: string; canAssign: boolean; canViewAssigned: boolean }>;

// Feature flag: the "Leads without an owner" section is hidden, not removed (T-177).
const SHOW_UNMATCHED_OWNERS_UI = false;

/** Badge class for the import status: completed green, failed red, otherwise amber. */
function statusBadgeClass(status: ImportProgressResponse["status"]): string {
  if (status === "completed") return "badge badge-ok";
  if (status === "failed") return "badge badge-danger";
  return "badge badge-warn";
}

const MESSAGE_FAILED_IMPORT =
  "The import stopped because of a problem with the file or the server. Ask an administrator for help.";

/** Renders progress, completed-import summaries and the separately gated owner panel. */
export default function ImportProgress({ importId, canAssign, canViewAssigned }: Props) {
  const [progress, setProgress] = useState<ImportProgressResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Poll until the server says the import is finished. A failed poll keeps the last numbers,
  // shows the problem and tries again on the next tick (a short outage must not end the page).
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function poll() {
      const result = await getImportProgressImportsImportIdProgressGet({
        path: { import_id: importId },
      });
      if (cancelled) return;
      if (result.data) {
        setProgress(result.data);
        setError(null);
        if (result.data.finished) return;
      } else {
        setError(errorMessage(result.error, result.response));
      }
      timer = setTimeout(() => void poll(), POLL_INTERVAL_MS);
    }
    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [importId]);

  if (!progress) {
    return error ? <p role="alert">{error}</p> : <p>Loading the import…</p>;
  }

  return (
    <section aria-labelledby="progress-title">
      <h2 id="progress-title">Import progress</h2>
      <div className="card progress-card">
        <p className="progress-status">
          Status:{" "}
          <span className={statusBadgeClass(progress.status)}>{statusText(progress.status)}</span>
        </p>
        <progress
          className="progress-bar"
          max={100}
          value={progress.percent}
          aria-label="Import progress"
          aria-valuetext={`${progress.percent}%`}
        />
        <p className="muted">
          {progress.received} of {progress.row_count} rows ({progress.percent}%)
        </p>
        {error && <p role="alert">{error}</p>}

        <h3>{progress.finished ? "Final counts" : "So far"}</h3>
        <StatGrid
          stats={[
            { label: "New leads", value: progress.imported },
            { label: "Leads updated", value: progress.updated },
            { label: "Unchanged", value: progress.unchanged },
            { label: "Possible duplicates", value: progress.duplicates_found },
            { label: "Quarantined", value: progress.quarantined },
            { label: "Rejected", value: progress.rejected },
          ]}
        />

        {progress.status === "failed" && <p role="alert">{MESSAGE_FAILED_IMPORT}</p>}
        {progress.finished && (
          <Link className="button progress-report-link" href={`/leads/import/${importId}/report`}>
            View the full report
          </Link>
        )}
      </div>
      {/* Hidden for now (T-177): the owner-assignment panel and its backend stay intact. Set
          SHOW_UNMATCHED_OWNERS_UI to true to bring the "Leads without an owner" section back. */}
      {SHOW_UNMATCHED_OWNERS_UI && progress.status === "completed" && canAssign && (
        <UnmatchedOwnersPanel importId={importId} />
      )}
      {progress.status === "completed" && canViewAssigned && (
        <AssignedLeadsPanel importId={importId} />
      )}
    </section>
  );
}
