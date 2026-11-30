"use client";

/**
 * Read-only version history of one content setting (task M4-A5, D-112, D-113).
 *
 * Needed so every BD user can see how the voice, a profile or a structure changed over time
 * (version number, date and the values at that version). It loads on demand, when the person
 * opens it, and is reloaded when `refreshKey` changes (after a save or a restore). The author
 * is deliberately not shown: version rows carry only a user id and non-admins cannot look
 * names up. Restoring an earlier version is not offered (deferred).
 */
import { useState } from "react";

import type { ConfigVersionListResponse } from "@/lib/content/api";
import { formatDateTime, formatSnapshotValue } from "@/lib/content/config";
import { useLoad, type LoadResult } from "@/lib/content/useLoad";

/** The list itself; mounted only while the history is open, so it loads only then. */
function VersionList({
  load,
  refreshKey,
}: Readonly<{
  load: () => Promise<LoadResult<ConfigVersionListResponse>>;
  refreshKey: string;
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
    <ol className="version-list">
      {versions.map((version) => (
        <li key={version.version_number}>
          <strong>Version {version.version_number}</strong>, {formatDateTime(version.created_at)}
          <dl>
            {Object.entries(version.snapshot).map(([field, value]) => (
              <div key={field}>
                <dt>{field.replaceAll("_", " ")}</dt>
                <dd>{formatSnapshotValue(value)}</dd>
              </div>
            ))}
          </dl>
        </li>
      ))}
    </ol>
  );
}

/** Renders a "Show history" toggle and, when open, the list of versions, newest first. */
export default function VersionHistory({
  load,
  refreshKey,
  inline = false,
}: Readonly<{
  load: () => Promise<LoadResult<ConfigVersionListResponse>>;
  refreshKey: string;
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
            <VersionList load={load} refreshKey={refreshKey} />
          </div>
        )}
      </>
    );
  }
  return (
    <div>
      {toggle}
      {open && <VersionList load={load} refreshKey={refreshKey} />}
    </div>
  );
}
