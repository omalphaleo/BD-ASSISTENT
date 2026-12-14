"use client";

/**
 * A small dialog that asks for one mandatory written note before an action goes ahead.
 *
 * Needed because pausing, submitting changes and rejecting changes each require a reason that is
 * stored beside the action (T-253). The confirm button stays disabled while the note is blank;
 * the server enforces the same rule, so this is a convenience, not the check.
 */
import { useEffect, useId, useRef, useState } from "react";

const MAX_NOTE_LENGTH = 2000; // matches MAX_NOTE_LENGTH in the backend schemas

type Props = Readonly<{
  title: string;
  label: string;
  hint?: string;
  confirmLabel: string;
  busy?: boolean;
  /** When true the note may stay empty (for example the admin's optional overall note). */
  optional?: boolean;
  onConfirm: (note: string) => void;
  onCancel: () => void;
}>;

export default function NoteDialog({
  title,
  label,
  hint,
  confirmLabel,
  busy = false,
  optional = false,
  onConfirm,
  onCancel,
}: Props) {
  const [note, setNote] = useState("");
  const fieldId = useId();
  const fieldRef = useRef<HTMLTextAreaElement>(null);
  const trimmed = note.trim();

  // The cursor is ready to type as soon as the dialog opens (T-369).
  useEffect(() => {
    fieldRef.current?.focus();
  }, []);

  return (
    <div
      className="note-dialog-backdrop"
      onKeyDown={(event) => {
        if (event.key === "Escape" && !busy) onCancel();
      }}
    >
      <section
        className="card note-dialog"
        role="dialog"
        aria-label={title}
        aria-modal="true"
      >
        <h2 className="campaign-card-title">{title}</h2>
        <label htmlFor={fieldId}>{label}</label>
        <textarea
          id={fieldId}
          ref={fieldRef}
          className="input"
          rows={4}
          maxLength={MAX_NOTE_LENGTH}
          value={note}
          required={!optional}
          onChange={(event) => setNote(event.target.value)}
        />
        {hint && <p className="monitor-muted">{hint}</p>}
        <div className="row-actions">
          <button
            className="button"
            type="button"
            disabled={busy || (!optional && trimmed === "")}
            onClick={() => onConfirm(trimmed)}
          >
            {confirmLabel}
          </button>
          <button
            className="button button-secondary"
            type="button"
            disabled={busy}
            onClick={onCancel}
          >
            Cancel
          </button>
        </div>
      </section>
    </div>
  );
}
