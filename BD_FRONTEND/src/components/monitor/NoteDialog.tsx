"use client";

/**
 * A small dialog that asks for one mandatory written note before an action goes ahead.
 *
 * Needed because pausing, submitting changes and rejecting changes each require a reason that is
 * stored beside the action (T-253). The confirm button stays disabled while the note is blank;
 * the server enforces the same rule, so this is a convenience, not the check. Built on the shared
 * Dialog (focus trap, Escape, backdrop) and Button, so it looks like every other modal.
 */
import { useId, useState } from "react";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import styles from "@/components/ui/ui.module.css";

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
  const trimmed = note.trim();

  // The shared Dialog focuses its first control, which is the note field (T-369). Escape and a
  // click outside cancel, except while the action is running.
  return (
    <Dialog
      title={title}
      onClose={() => {
        if (!busy) onCancel();
      }}
      footer={
        <>
          <Button disabled={busy} onClick={onCancel}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={busy || (!optional && trimmed === "")}
            onClick={() => onConfirm(trimmed)}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className={styles.field}>
        <label className={styles.label} htmlFor={fieldId}>
          {label}
        </label>
        <textarea
          id={fieldId}
          className={styles.control}
          rows={4}
          maxLength={MAX_NOTE_LENGTH}
          value={note}
          required={!optional}
          onChange={(event) => setNote(event.target.value)}
        />
        {hint && <p className={styles.helper}>{hint}</p>}
      </div>
    </Dialog>
  );
}
