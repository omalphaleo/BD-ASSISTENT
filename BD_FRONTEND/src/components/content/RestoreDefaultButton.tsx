"use client";

/**
 * "Restore default" button with a confirmation step (task M4-A5, D-112).
 *
 * Needed because restoring replaces the admin's wording with the built-in default, so one
 * accidental click must not do it. The first click asks, the second confirms. The server does
 * the restore and decides who may; this component only collects the confirmation.
 */
import { useState } from "react";

/** Renders the button; `onConfirm` runs the restore after the second click. */
export default function RestoreDefaultButton({
  label,
  busy,
  onConfirm,
}: Readonly<{ label: string; busy: boolean; onConfirm: () => void }>) {
  const [asking, setAsking] = useState(false);

  if (!asking) {
    return (
      <button
        className="button button-secondary"
        type="button"
        disabled={busy}
        onClick={() => setAsking(true)}
      >
        {label}
      </button>
    );
  }
  return (
    <span className="row-actions" role="group" aria-label="Confirm restore">
      <span>This replaces the current wording with the built-in default.</span>
      <button
        className="button"
        type="button"
        disabled={busy}
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        Confirm restore
      </button>
      <button className="button button-secondary" type="button" onClick={() => setAsking(false)}>
        Keep current wording
      </button>
    </span>
  );
}
