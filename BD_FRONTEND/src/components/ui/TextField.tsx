/**
 * The shared text field: visible label above the box, helper text and an inline error.
 *
 * Needed so every form has the same label, height (40px), radius, focus ring and plain-language
 * validation message placed next to the field. The label is tied to the input with htmlFor/id and
 * the helper or error text with aria-describedby.
 */
import { useId, type InputHTMLAttributes } from "react";

import styles from "@/components/ui/ui.module.css";

type Props = Readonly<
  Omit<InputHTMLAttributes<HTMLInputElement>, "id"> & {
    label: string;
    helperText?: string;
    /** Inline validation message; marks the field invalid. */
    error?: string | null;
    id?: string;
    /** Class for the outer wrapper (label + input), for page-specific sizing. */
    wrapperClassName?: string;
  }
>;

/** Renders label, input and the helper or error line. */
export default function TextField({
  label,
  helperText,
  error,
  id,
  className,
  wrapperClassName,
  "aria-describedby": describedBy,
  ...rest
}: Props) {
  const autoId = useId();
  const inputId = id ?? autoId;
  const noteId = `${inputId}-note`;
  const note = error ?? helperText;
  return (
    <div className={`${styles.field} ${wrapperClassName ?? ""}`.trim()}>
      <label className={styles.label} htmlFor={inputId}>
        {label}
      </label>
      <input
        {...rest}
        id={inputId}
        className={`${styles.control} ${className ?? ""}`.trim()}
        aria-invalid={error ? true : undefined}
        aria-describedby={[describedBy, note ? noteId : undefined].filter(Boolean).join(" ") || undefined}
      />
      {note && (
        <p id={noteId} className={error ? styles.errorText : styles.helper} role={error ? "alert" : undefined}>
          {note}
        </p>
      )}
    </div>
  );
}
