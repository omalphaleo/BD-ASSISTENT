"use client";

/**
 * The "Preview as recipient" dialog of the review page (T-528).
 *
 * Needed so a rep, manager or admin can check the logo, the styled signature and the footer of
 * a saved draft before anything is sent. It asks the server for the rendered email (the same
 * code as sending) every time it opens, shows the subject and the HTML in the sandboxed email
 * frame, and says that only the saved draft is shown. Mount it only while open, so a reopen
 * always fetches again and never shows a stale preview. It holds no rule: the server decides
 * who may look and what the email contains.
 */
import { useEffect, useState } from "react";

import SandboxedEmail from "@/components/outbox/SandboxedEmail";
import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import {
  previewEmailSequencesSequenceIdEmailsStepPreviewGet,
  type DraftPreviewResponse,
} from "@/lib/review/api";
import { describePreviewFailure } from "@/lib/review/review";

/** What one request round returned; `round` tells which request the answer belongs to. */
type Loaded = Readonly<{
  round: number;
  preview: DraftPreviewResponse | null;
  error: string | null;
}>;

/** Fetches and shows one email of a sequence as the recipient will see it. */
export default function RecipientPreviewDialog({
  sequenceId,
  step,
  onClose,
}: Readonly<{ sequenceId: string; step: number; onClose: () => void }>) {
  const [round, setRound] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await previewEmailSequencesSequenceIdEmailsStepPreviewGet({
        path: { sequence_id: sequenceId, step },
      });
      if (cancelled) return;
      setLoaded({
        round,
        preview: result.data ?? null,
        error: result.data ? null : describePreviewFailure(result.response?.status, result.error),
      });
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [sequenceId, step, round]);

  // Loading until the newest request has answered.
  const loading = loaded === null || loaded.round !== round;
  const preview = loading ? null : loaded.preview;
  const error = loading ? null : loaded.error;

  return (
    <Dialog
      title="Preview as recipient"
      onClose={onClose}
      closeLabel="Close preview"
      size="wide"
      footer={<Button onClick={onClose}>Close</Button>}
    >
      {loading && <p aria-live="polite">Loading…</p>}
      {error && (
        <p className="notice notice-error" role="alert">
          <span>{error}</span>
          <Button onClick={() => setRound((current) => current + 1)}>Try again</Button>
        </p>
      )}
      {preview && (
        <>
          <p>
            <strong>Subject:</strong> {preview.subject}
          </p>
          <SandboxedEmail html={preview.html_body} fullPage />
          <p className="hint">Shows the saved draft. Save your edits first.</p>
        </>
      )}
    </Dialog>
  );
}
