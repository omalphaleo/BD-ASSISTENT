"use client";

/**
 * Progress and result view of a running or finished import (task M2-A4 UI; D-050, D-075).
 *
 * Needed so the uploader sees how far a large import is instead of a frozen page. It asks the
 * server for the counters every few seconds until the import is finished and shows them as the
 * server reports them (nothing is calculated here). As soon as the import is finished (completed
 * or failed) the full import report is shown in its place (T-271); the separate unmatched-owner
 * assignment panel remains independently gated.
 */
import { useEffect, useState } from "react";

import "@/lib/api-client";
import { getImportProgressImportsImportIdProgressGet } from "@/lib/api/sdk.gen";
import type { ImportProgressResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import { POLL_INTERVAL_MS, statusText } from "@/lib/import/progress";

import ImportReport from "@/components/import/ImportReport";
import StatGrid from "@/components/import/StatGrid";
import UnmatchedOwnersPanel from "@/components/import/UnmatchedOwnersPanel";

type Props = Readonly<{ importId: string; canAssign: boolean }>;

// Feature flag: the "Leads without an owner" section is hidden, not removed (T-177).
const SHOW_UNMATCHED_OWNERS_UI = false;

/** Badge class for the import status: completed green, failed red, otherwise amber. */
function statusBadgeClass(status: ImportProgressResponse["status"]): string {
  if (status === "completed") return "badge badge-ok";
  if (status === "failed") return "badge badge-danger";
  return "badge badge-warn";
}

/** Renders progress, completed-import summaries and the separately gated owner panel. */
export default function ImportProgress({ importId, canAssign }: Props) {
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

  // Finished (completed or failed): the full report replaces the progress card at once, so the
  // user never has to click through to it (T-271). It fetches its own data when it mounts and
  // explains a failed import itself.
  if (progress.finished) {
    return (
      <>
        <ImportReport importId={importId} inline />
        {/* Hidden for now (T-177): the owner-assignment panel and its backend stay intact. Set
            SHOW_UNMATCHED_OWNERS_UI to true to bring the "Leads without an owner" section back. */}
        {SHOW_UNMATCHED_OWNERS_UI && progress.status === "completed" && canAssign && (
          <UnmatchedOwnersPanel importId={importId} />
        )}
      </>
    );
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

        <h3>So far</h3>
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
      </div>
    </section>
  );
}
