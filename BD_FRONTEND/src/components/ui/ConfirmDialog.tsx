"use client";

/**
 * The shared ConfirmDialog: the confirmation step for destructive or hard-to-undo actions.
 *
 * Needed so such actions always say exactly what will be affected ("Remove Jane Doe from Q1 push")
 * before they run, with Cancel first and the action button named after the action, not "OK".
 * Pausing sending is NOT confirmed (it must stay immediate). It only asks; the caller runs the action.
 */
import type { ReactNode } from "react";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";

/** Renders an alert dialog with Cancel and one confirm button. */
export default function ConfirmDialog({
  title,
  children,
  confirmLabel,
  tone = "danger",
  busy = false,
  onConfirm,
  onCancel,
}: Readonly<{
  title: string;
  /** What will happen and to what: name the lead, campaign or count affected. */
  children: ReactNode;
  confirmLabel: string;
  /** "danger" for deleting or removing; "warning" for things that are hard to reverse. */
  tone?: "danger" | "warning";
  /** Shows a spinner on the confirm button while the action runs. */
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}>) {
  return (
    <Dialog
      role="alertdialog"
      title={title}
      onClose={onCancel}
      footer={
        <>
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button variant={tone} loading={busy} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      {children}
    </Dialog>
  );
}
