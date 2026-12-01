"use client";

/**
 * Version history of one content setting, with restore for admins (task M4-A5, D-112, D-113).
 *
 * Needed so every BD user can see how the voice, a profile or a structure changed over time
 * (version number, date and the values at that version), and so an admin can pick any earlier
 * version (V1, V2, V3...) and make it the current wording. It loads on demand, when the person
 * opens it, and is reloaded when `refreshKey` changes (after a save or a restore). The author
 * is deliberately not shown: version rows carry only a user id and non-admins cannot look
 * names up. A restore button appears only when the host passes `onRestore` (admins); it asks
 * for a second click, and the server still decides who may restore.
 */
import { useState } from "react";

import type { ConfigVersionListResponse } from "@/lib/content/api";
import { buildVersionRows, formatDateTime } from "@/lib/content/config";
import { useLoad, type LoadResult } from "@/lib/content/useLoad";

/** Restore cell of one row: a button, then "Confirm restore" / "Cancel" on the second step. */
function RestoreCell({
  number,
  isCurrent,
  busy,
  onRestore,
}: Readonly<{
  number: number;
  isCurrent: boolean;
  busy: boolean;
  onRestore: (versionNumber: number) => void;
}>) {
  const [asking, setAsking] = useState(false);
  // The server says which version equals the live wording; restoring it would change nothing.
  if (isCurrent) return <span className="muted">Current</span>;
  if (!asking) {
    return (
      <button
        className="button button-secondary"
        type="button"
        disabled={busy}
        onClick={() => setAsking(true)}
      >
        {`Restore v${number}`}
      </button>
    );
  }
  return (
    <span className="row-actions" role="group" aria-label={`Confirm restore of v${number}`}>
      <button
        className="button"
        type="button"
        disabled={busy}
        onClick={() => {
          setAsking(false);
          onRestore(number);
        }}
      >
        {`Confirm restore v${number}`}
      </button>
      <button className="button button-secondary" type="button" onClick={() => setAsking(false)}>
        Cancel
      </button>
    </span>
  );
}

/** The list itself; mounted only while the history is open, so it loads only then. */
function VersionList({
  load,
  refreshKey,
  onRestore,
  busy,
}: Readonly<{
  load: () => Promise<LoadResult<ConfigVersionListResponse>>;
  refreshKey: string;
  onRestore?: (versionNumber: number) => void;
  busy: boolean;
}>) {
  const { data, error, loading } = useLoad(load, refreshKey);
  if (loading) return <p aria-live="polite">Loading history…</p>;
  if (error) {
    return (
      <p className="notice notice-error" role="alert">
        {error}
      </p>
    );
  }
  const versions = data?.versions ?? [];
  if (versions.length === 0) {
    return <p>No changes yet: this is still the original default.</p>;
  }
  return (
    <table className="data-table version-table">
      <thead>
        <tr>
          <th scope="col">Version</th>
          <th scope="col">Date</th>
          <th scope="col">What changed</th>
          {onRestore && <th scope="col">Restore</th>}
        </tr>
      </thead>
      <tbody>
        {buildVersionRows(versions).map((row) => (
          <tr key={row.number}>
            <th scope="row" className="version-number">
              v{row.number}
            </th>
            <td className="version-date">{formatDateTime(row.createdAt)}</td>
            <td>
              {row.changes.length === 0 ? (
                <span className="muted">Reset to the default (no text)</span>
              ) : (
                <dl className="version-changes">
                  {row.changes.map((change) => (
                    <div key={change.label}>
                      <dt>{change.label}</dt>
                      <dd>{change.value}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </td>
            {onRestore && (
              <td>
                <RestoreCell
                  number={row.number}
                  isCurrent={row.number === data?.current_version}
                  busy={busy}
                  onRestore={onRestore}
                />
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Renders a "Show history" toggle and, when open, the list of versions, newest first. */
export default function VersionHistory({
  load,
  refreshKey,
  inline = false,
  onRestore,
  busy = false,
}: Readonly<{
  load: () => Promise<LoadResult<ConfigVersionListResponse>>;
  refreshKey: string;
  /** Admin only: makes the given version the current wording; omit to keep the list read-only. */
  onRestore?: (versionNumber: number) => void;
  /** True while a save or restore is running, so the restore buttons are disabled. */
  busy?: boolean;
  /**
   * True when the host puts this in a flex footer row (T-179): the toggle joins the row, pushed
   * to the right, and the opened list takes its own full-width line below.
   */
  inline?: boolean;
}>) {
  const [open, setOpen] = useState(false);
  const toggle = (
    <button
      className={inline ? "button button-secondary history-toggle" : "button button-secondary"}
      type="button"
      onClick={() => setOpen(!open)}
    >
      {open ? "Hide history" : "Show history"}
    </button>
  );
  if (inline) {
    return (
      <>
        {toggle}
        {open && (
          <div className="history-panel">
            <VersionList load={load} refreshKey={refreshKey} onRestore={onRestore} busy={busy} />
          </div>
        )}
      </>
    );
  }
  return (
    <div>
      {toggle}
      {open && <VersionList load={load} refreshKey={refreshKey} onRestore={onRestore} busy={busy} />}
    </div>
  );
}
