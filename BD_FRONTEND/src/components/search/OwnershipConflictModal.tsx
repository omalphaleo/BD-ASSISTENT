"use client";

/**
 * Confirmation dialog for ownership conflicts during bulk assignment or campaign creation.
 */
import { useEffect, useId, useRef } from "react";

import styles from "@/components/search/search.module.css";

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
  const titleId = useId();
  const messageId = useId();
  const cancelButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    cancelButtonRef.current?.focus();

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        onCancel();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, busy, onCancel]);

  if (!open) return null;

  return (
    <div
      className={styles.modalBackdrop}
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget && !busy) onCancel();
      }}
    >
      <div
        className={styles.modalDialog}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={messageId}
      >
        <div className={styles.modalHeader}>
          <span className={`${styles.badge} ${styles.badgeWarn}`}>Ownership conflict</span>
          <h2 className={styles.modalTitle} id={titleId}>
            {title}
          </h2>
        </div>

        <p className={styles.modalMessage} id={messageId}>
          {message}
        </p>

        {items.length > 0 && (
          <ul className={styles.modalList} aria-label="Conflicting leads">
            {items.map((item) => (
              <li className={styles.modalListItem} key={item.id}>
                {item.text}
              </li>
            ))}
          </ul>
        )}

        <div className={styles.modalActions}>
          <button
            ref={cancelButtonRef}
            className={styles.secondary}
            type="button"
            disabled={busy}
            onClick={onCancel}
          >
            {cancelLabel}
          </button>
          {secondaryLabel && onSecondary && (
            <button
              className={styles.secondary}
              type="button"
              disabled={busy}
              onClick={onSecondary}
            >
              {secondaryLabel}
            </button>
          )}
          <button
            className={`${styles.primary} ${styles.modalConfirm}`}
            type="button"
            disabled={busy}
            onClick={onPrimary}
          >
            {primaryLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
