"use client";

/**
 * Dialog that asks an Admin for the written reason of a Reject or Revoke (task M7-B6).
 *
 * Needed because the server requires a 1 to 500 character reason for both actions and shows it to
 * the mailbox owner. The confirm button stays disabled while the reason is blank; the server
 * checks the same rule, so this is a convenience, not the check. Built on the shared Dialog.
 */
import { useId, useState, type ReactNode } from "react";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import styles from "@/components/ui/ui.module.css";
import { MAX_NOTE_LENGTH } from "@/lib/admin/mailboxes";

type Props = Readonly<{
  title: string;
  /** What will happen and to which mailbox. */
  children: ReactNode;
  confirmLabel: string;
  busy?: boolean;
  onConfirm: (note: string) => void;
  onCancel: () => void;
}>;

/** Renders the reason form; the caller runs the action with the trimmed note. */
export default function DecisionDialog({
  title,
  children,
  confirmLabel,
  busy = false,
  onConfirm,
  onCancel,
}: Props) {
  const [note, setNote] = useState("");
  const fieldId = useId();
  const trimmed = note.trim();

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
            variant="danger"
            loading={busy}
            disabled={trimmed === ""}
            onClick={() => onConfirm(trimmed)}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className={styles.field}>
        <div>{children}</div>
        <label className={styles.label} htmlFor={fieldId}>
          Reason (shown to the mailbox owner)
        </label>
        <textarea
          id={fieldId}
          className={styles.control}
          rows={4}
          maxLength={MAX_NOTE_LENGTH}
          value={note}
          required
          onChange={(event) => setNote(event.target.value)}
        />
        <p className={styles.helper}>
          {note.length} / {MAX_NOTE_LENGTH}
        </p>
      </div>
    </Dialog>
  );
}
