/**
 * The shared dropdown: a native `<select>` with a visible chevron and a label above it.
 *
 * Needed so a select no longer looks like a text box. Native keeps keyboard and screen reader
 * behaviour for free; only the arrow is drawn by us. Same height, radius and focus ring as TextField.
 */
import { useId, type ReactNode, type SelectHTMLAttributes } from "react";

import styles from "@/components/ui/ui.module.css";

type Props = Readonly<
  Omit<SelectHTMLAttributes<HTMLSelectElement>, "id"> & {
    label: string;
    /** Hides the label visually (it stays for screen readers) when the context already names it. */
    hideLabel?: boolean;
    helperText?: string;
    id?: string;
    /** Class for the outer wrapper (label + select), for page-specific sizing. */
    wrapperClassName?: string;
    children: ReactNode;
  }
>;

/** Renders label, select with chevron and optional helper text. */
export default function Select({
  label,
  hideLabel = false,
  helperText,
  id,
  className,
  wrapperClassName,
  children,
  "aria-describedby": describedBy,
  ...rest
}: Props) {
  const autoId = useId();
  const selectId = id ?? autoId;
  const noteId = `${selectId}-note`;
  return (
    <div className={`${styles.field} ${wrapperClassName ?? ""}`.trim()}>
      <label className={hideLabel ? "visually-hidden" : styles.label} htmlFor={selectId}>
        {label}
      </label>
      <div className={styles.selectWrap}>
        <select
          {...rest}
          id={selectId}
          className={`${styles.control} ${styles.select} ${className ?? ""}`.trim()}
          aria-describedby={[describedBy, helperText ? noteId : undefined].filter(Boolean).join(" ") || undefined}
        >
          {children}
        </select>
        <svg
          className={styles.selectChevron}
          width="14"
          height="14"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M4 6l4 4 4-4" />
        </svg>
      </div>
      {helperText && (
        <p id={noteId} className={styles.helper}>
          {helperText}
        </p>
      )}
    </div>
  );
}
