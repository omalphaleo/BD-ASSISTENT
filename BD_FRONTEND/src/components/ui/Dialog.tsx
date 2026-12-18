"use client";

/**
 * The shared Dialog and Drawer: one modal pattern for create and edit forms and for confirmations.
 *
 * Needed so every overlay traps focus inside, closes with Escape, returns focus to the control that
 * opened it, is named for screen readers (aria-labelledby) and blocks the page behind it. `placement`
 * "center" is a dialog, "right" is a drawer (same behaviour, slides in from the edge). Rendering
 * in a portal keeps it above sticky headers. It holds no business rule: the caller owns the form.
 */
import {
  useEffect,
  useId,
  useRef,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

import styles from "@/components/ui/ui.module.css";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export type DialogProps = Readonly<{
  title: string;
  /** Short text under the title. */
  description?: ReactNode;
  children: ReactNode;
  /** Buttons row at the bottom, usually Cancel then the one primary action. */
  footer?: ReactNode;
  onClose: () => void;
  placement?: "center" | "right";
  /** "alertdialog" is for confirmations: a click outside does not close it. */
  role?: "dialog" | "alertdialog";
  /** Label for a close (X) button in the header (T-234); the button is shown only when given. */
  closeLabel?: string;
  /** False keeps a backdrop click from closing it, e.g. while a form has unsaved changes (T-234). */
  dismissOnBackdrop?: boolean;
  /** "form" is a wider panel (about 560px) for edit forms (T-234); "wide" is 40% wider and tighter (T-239). */
  size?: "default" | "form" | "wide" | "drawerWide" | "list" | "compact";
}>;

/** Renders the overlay; mount it only while it is open (`open && <Dialog …/>`). */
export default function Dialog({
  title,
  description,
  children,
  footer,
  onClose,
  placement = "center",
  role = "dialog",
  closeLabel,
  dismissOnBackdrop = true,
  size = "default",
}: DialogProps) {
  const titleId = useId();
  const descriptionId = useId();
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Remember what had focus so closing the dialog puts the user back where they were.
    const opener = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;
    const first = panel?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? panel)?.focus();
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
      opener?.focus?.();
    };
  }, []);

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape") {
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key !== "Tab") return;
    // Keep Tab and Shift+Tab inside the panel.
    const items = Array.from(panelRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []);
    if (items.length === 0) {
      event.preventDefault();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return createPortal(
    <div
      className={styles.backdrop}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && role === "dialog" && dismissOnBackdrop) onClose();
      }}
    >
      <div
        ref={panelRef}
        role={role}
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        className={[styles.dialog, placement === "right" ? styles.drawer : "", size === "form" ? styles.dialogForm : "", size === "wide" ? styles.dialogWide : "", size === "drawerWide" ? styles.drawerWide : "", size === "list" ? styles.dialogList : "", size === "compact" ? styles.dialogCompact : ""]
          .filter(Boolean)
          .join(" ")}
        onKeyDown={onKeyDown}
      >
        <header className={styles.dialogHeader}>
          <h2 id={titleId} className={styles.dialogTitle}>
            {title}
          </h2>
          {description && (
            <p id={descriptionId} className={styles.dialogDescription}>
              {description}
            </p>
          )}
          {closeLabel && (
            <button type="button" className={styles.dialogClose} aria-label={closeLabel} onClick={onClose}>
              ×
            </button>
          )}
        </header>
        <div className={styles.dialogBody}>{children}</div>
        {footer && <footer className={styles.dialogFooter}>{footer}</footer>}
      </div>
    </div>,
    document.body,
  );
}
