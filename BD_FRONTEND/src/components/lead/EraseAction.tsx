"use client";

/**
 * The erase action of one lead: a reason and a two-step confirmation (task M3-B6, D-099).
 *
 * Needed so an admin can honour a request to delete a person's data. The button is shown to every
 * signed-in user as a convenience only: the server allows an admin and refuses everyone else (a
 * refusal appears as a message), requires the reason, and decides what is removed. Erasing
 * cannot be undone, so the action needs a second click after the reason is typed.
 */
import { useState } from "react";

import { erasePersonPeoplePersonIdErasePost, type ErasureResponse } from "@/lib/api-client";
import { describeReviewFailure } from "@/lib/quality/review";

type Props = Readonly<{
  personId: string;
  /** Called with the server's answer once the lead is erased. */
  onErased: (result: ErasureResponse) => void;
}>;

/** Renders the Erase button, then the reason field and the confirm step. */
export default function EraseAction({ personId, onErased }: Props) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function confirm() {
    setBusy(true);
    setNotice(null);
    const result = await erasePersonPeoplePersonIdErasePost({
      path: { person_id: personId },
      body: { reason },
    });
    setBusy(false);
    if (!result.data) {
      setNotice(describeReviewFailure(result.response?.status, result.error));
      return;
    }
    onErased(result.data);
  }

  return (
    <section aria-label="Erase lead">
      <h2>Erase lead</h2>
      {!open && (
        <button className="button button-secondary" type="button" onClick={() => setOpen(true)}>
          Erase this lead…
        </button>
      )}
      {open && (
        <div>
          <p>
            This permanently deletes the lead and everything stored about them: addresses, notes,
            timeline, contact history and the original imported rows. Their email addresses stay on
            the opt-out list so they are never contacted again. This cannot be undone.
          </p>
          <label className="field">
            <span>Reason (do not include personal details)</span>
            <input type="text" value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <div className="row-actions">
            <button className="button" type="button" disabled={busy} onClick={() => void confirm()}>
              Confirm erase
            </button>
            <button
              className="button button-secondary"
              type="button"
              onClick={() => {
                setOpen(false);
                setNotice(null);
              }}
            >
              Keep this lead
            </button>
          </div>
        </div>
      )}
      {notice && (
        <p className="notice notice-error" role="alert">
          {notice}
        </p>
      )}
    </section>
  );
}
