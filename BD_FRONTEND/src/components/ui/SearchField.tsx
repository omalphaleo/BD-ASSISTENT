/**
 * The shared search box: a text input with a magnifier icon inside and a label above.
 *
 * Needed for free-text search boxes (for example the sentence search on Leads) so they all look
 * alike. The caller owns Enter and Escape handling through the normal input props.
 */
import { useId, type InputHTMLAttributes } from "react";

import styles from "@/components/ui/ui.module.css";

type Props = Readonly<
  Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "type"> & {
    label: string;
    /** Hides the label visually (it stays for screen readers) when the context already names the box. */
    hideLabel?: boolean;
    helperText?: string;
    id?: string;
  }
>;

/** Renders label, icon and input; `type="search"` is avoided so the browser adds no extra clear button. */
export default function SearchField({
  label,
  hideLabel = false,
  helperText,
  id,
  className,
  "aria-describedby": describedBy,
  ...rest
}: Props) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const noteId = `${inputId}-note`;
  return (
    <div className={styles.field}>
      <label className={hideLabel ? "visually-hidden" : styles.label} htmlFor={inputId}>
        {label}
      </label>
      <div className={styles.searchWrap}>
        <svg
          className={styles.searchIcon}
          width="16"
          height="16"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <circle cx="7" cy="7" r="4.5" />
          <path d="M10.5 10.5L14 14" />
        </svg>
        <input
          {...rest}
          id={inputId}
          type="text"
          className={`${styles.control} ${styles.searchInput} ${className ?? ""}`.trim()}
          aria-describedby={[describedBy, helperText ? noteId : undefined].filter(Boolean).join(" ") || undefined}
        />
      </div>
      {helperText && (
        <p id={noteId} className={styles.helper}>
          {helperText}
        </p>
      )}
    </div>
  );
}
