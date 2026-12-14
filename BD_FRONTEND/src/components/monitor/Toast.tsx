"use client";

/**
 * A small pop-up confirmation that disappears by itself after five seconds.
 *
 * Needed so a rep who saves an edit or submits changes gets a clear confirmation that does not
 * stay on screen (T-367, T-369). It is announced to screen readers (role="status") and can be
 * dismissed early. The timer starts when the toast appears and is cleared on unmount; the parent
 * gives each new toast a new `key`, so showing the same text again restarts it. The latest
 * `onDismiss` is kept in a ref so a parent re-render (the monitor polls) never resets the timer.
 */
import { useEffect, useRef } from "react";

export const TOAST_MS = 5000;

type Props = Readonly<{ message: string; onDismiss: () => void }>;

export default function Toast({ message, onDismiss }: Props) {
  const dismiss = useRef(onDismiss);
  useEffect(() => {
    dismiss.current = onDismiss;
  });
  useEffect(() => {
    const timer = setTimeout(() => dismiss.current(), TOAST_MS);
    return () => clearTimeout(timer);
  }, []);

  return (
    <div className="toast" role="status">
      <span>{message}</span>
      <button
        className="toast-close"
        type="button"
        aria-label="Dismiss"
        onClick={onDismiss}
      >
        ×
      </button>
    </div>
  );
}
