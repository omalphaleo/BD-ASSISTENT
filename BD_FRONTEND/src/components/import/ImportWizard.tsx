"use client";

/**
 * Entry of the import wizard: the upload step and the upload history (M2-A1, M2-A2, M2-A4 UI, T-175).
 *
 * Needed so a finished upload moves to the import's own address, /leads/import/[importId], where
 * ImportRunner shows the profile, mapping, preview and progress steps. Giving the import a URL is
 * what lets a refresh or a shared link resume it. The history table below the upload form is
 * reloaded when an upload succeeds. It holds no business rules.
 *
 * T-636: after an upload the page stays here: the form shows a success banner and the new history
 * row is highlighted for about 8 seconds (or until the next upload starts). The import itself is
 * opened from its file name link in the history, as before.
 */
import { useEffect, useState } from "react";

import ImportHistory from "@/components/import/ImportHistory";
import UploadWizard from "@/components/import/UploadWizard";

/** How long the new history row stays highlighted. */
const HIGHLIGHT_MS = 8000;

/** Renders the upload step and the history; the page stays put after an upload (T-636). */
export default function ImportWizard() {
  const [historyVersion, setHistoryVersion] = useState(0);
  const [highlightId, setHighlightId] = useState<string | null>(null);

  // The new-row highlight fades after about 8 seconds.
  useEffect(() => {
    if (!highlightId) return;
    const timer = window.setTimeout(() => setHighlightId(null), HIGHLIGHT_MS);
    return () => window.clearTimeout(timer);
  }, [highlightId]);

  return (
    <>
      <UploadWizard
        onUploadStart={() => setHighlightId(null)}
        onUploaded={(upload) => {
          setHistoryVersion((version) => version + 1);
          setHighlightId(upload.id);
        }}
      />
      <ImportHistory refreshKey={historyVersion} highlightId={highlightId} />
    </>
  );
}
