"use client";

/**
 * The wide edit modal: form, live preview and (optional) version history side by side.
 *
 * Needed so the Industry/size profile editor and the Saved segment editor share one layout
 * (T-595): header with an edit icon, title and close X; three scrolling columns separated by thin
 * lines; footer with the secondary action on the left and Cancel/Save on the right. It holds no
 * data or business rule: callers pass the three panes and the footer buttons as slots, and the
 * history column disappears when `history` is not given. Focus trap, Escape, focus return and
 * the aria-labelledby name work like the shared Dialog.
 */
import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

import styles from "@/components/ui/EditorModal.module.css";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

const ICON_PROPS = {
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": true,
} as const;

/** Pencil-and-page icon in the header tile. */
function EditIcon() {
  return (
    <svg {...ICON_PROPS} width="22" height="22">
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" />
    </svg>
  );
}

/** Eye icon beside "Live preview". */
function EyeIcon() {
  return (
    <svg {...ICON_PROPS} width="20" height="20">
      <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

/** Clock-with-arrow icon beside "Version history". */
function HistoryIcon() {
  return (
    <svg {...ICON_PROPS} width="20" height="20">
      <path d="M3 12a9 9 0 1 0 3-6.7" />
      <path d="M3 4v5h5" />
      <path d="M12 7v5l3 2" />
    </svg>
  );
}

/** Floppy-disk icon for a primary Save button; exported so callers can put it in their button. */
export function SaveIcon() {
  return (
    <svg {...ICON_PROPS} width="18" height="18">
      <path d="M5 3h11l3 3v15H5Z" />
      <path d="M8 3v6h8V3" />
      <path d="M8 21v-7h8v7" />
    </svg>
  );
}

export type EditorModalProps = Readonly<{
  title: string;
  /** Short text under the title (for example the profile group). */
  description?: ReactNode;
  closeLabel: string;
  onClose: () => void;
  /** False keeps a backdrop click from closing the modal while there are unsaved edits. */
  dismissOnBackdrop?: boolean;
  /** Left column: the form. */
  form: ReactNode;
  /** Middle column: a read-only preview. */
  preview: ReactNode;
  /** Right column: the version history; leave out when the data has no versions (two columns). */
  history?: ReactNode;
  /** Footer, left side: the existing secondary action (for example "Restore default"). */
  footerStart?: ReactNode;
  /** Footer, right side: Cancel/Close and Save. */
  footerEnd: ReactNode;
}>;

/** Renders the modal in a portal; mount it only while it is open. */
export default function EditorModal({
  title,
  description,
  closeLabel,
  onClose,
  dismissOnBackdrop = true,
  form,
  preview,
  history,
  footerStart,
  footerEnd,
}: EditorModalProps) {
  const titleId = useId();
  const descriptionId = useId();
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Remember the opener so closing puts focus back where the user was.
    const opener = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;
    (panel?.querySelector<HTMLElement>(FOCUSABLE) ?? panel)?.focus();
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
        if (event.target === event.currentTarget && dismissOnBackdrop) onClose();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        className={styles.modal}
        onKeyDown={onKeyDown}
      >
        <header className={styles.header}>
          <span className={styles.headerTile} aria-hidden="true">
            <EditIcon />
          </span>
          <div className={styles.headerText}>
            <h2 id={titleId} className={styles.title}>
              {title}
            </h2>
            {description && (
              <p id={descriptionId} className={styles.description}>
                {description}
              </p>
            )}
          </div>
          <button type="button" className={styles.close} aria-label={closeLabel} onClick={onClose}>
            ×
          </button>
        </header>

        <div className={`${styles.body} ${history ? styles.threeColumns : styles.twoColumns}`}>
          <div className={`${styles.pane} ${styles.formPane}`}>{form}</div>
          <section className={`${styles.pane} ${styles.previewPane}`} aria-label="Live preview">
            <h3 className={styles.paneTitle}>
              <EyeIcon />
              Live preview
            </h3>
            {preview}
          </section>
          {history && (
            <section className={`${styles.pane} ${styles.historyPane}`} aria-label="Version history">
              <h3 className={styles.paneTitle}>
                <HistoryIcon />
                Version history
              </h3>
              {history}
            </section>
          )}
        </div>

        <footer className={styles.footer}>
          <div className={styles.footerStart}>{footerStart}</div>
          <div className={styles.footerEnd}>{footerEnd}</div>
        </footer>
      </div>
    </div>,
    document.body,
  );
}
