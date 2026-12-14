"use client";

/**
 * Confirmation dialog for ownership conflicts during bulk assignment or campaign creation.
 *
 * Needed so nobody overwrites another rep's leads by accident: it lists the leads in conflict and
 * asks first. Built on the shared Dialog (focus trap, Escape, focus restored to the opener), so
 * it behaves like every other confirmation; it holds no ownership rule, the screen decides.
 */
import styles from "@/components/search/search.module.css";
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";

export type ConflictModalItem = Readonly<{
  id: string;
  text: string;
}>;

export default function OwnershipConflictModal({
  open,
  title,
  message,
  items,
  primaryLabel,
  secondaryLabel,
  cancelLabel = "Cancel",
  busy = false,
  onPrimary,
  onSecondary,
  onCancel,
}: Readonly<{
  open: boolean;
  title: string;
  message: string;
  items: readonly ConflictModalItem[];
  primaryLabel: string;
  secondaryLabel?: string;
  cancelLabel?: string;
  busy?: boolean;
  onPrimary: () => void;
  onSecondary?: () => void;
  onCancel: () => void;
}>) {
  if (!open) return null;

  return (
    <Dialog
      role="alertdialog"
      title={title}
      // Escape cancels, except while the action is running.
      onClose={() => {
        if (!busy) onCancel();
      }}
      footer={
        <>
          <Button disabled={busy} onClick={onCancel}>
            {cancelLabel}
          </Button>
          {secondaryLabel && onSecondary && (
            <Button disabled={busy} onClick={onSecondary}>
              {secondaryLabel}
            </Button>
          )}
          <Button variant="primary" disabled={busy} onClick={onPrimary}>
            {primaryLabel}
          </Button>
        </>
      }
    >
      <Badge tone="warning">Ownership conflict</Badge>
      <p className={styles.modalMessage}>{message}</p>
      {items.length > 0 && (
        <ul className={styles.modalList} aria-label="Conflicting leads">
          {items.map((item) => (
            <li className={styles.modalListItem} key={item.id}>
              {item.text}
            </li>
          ))}
        </ul>
      )}
    </Dialog>
  );
}
