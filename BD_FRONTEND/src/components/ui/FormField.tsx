"use client";

/**
 * The shared FormField and the unsaved-changes hook: one layout for any form control.
 *
 * Needed so every form has the label above the control, a required marker, help text and an inline
 * error, all linked with ids (WCAG 1.3.1, 3.3.1), and so no form shows a browser validation popup
 * (callers pass their own message in `error` and put `noValidate` on the <form>). FormField
 * wraps controls that TextField does not cover (textarea, select groups, custom inputs).
 */
import { cloneElement, useEffect, useId, type ReactElement, type ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

type ControlProps = { id?: string; "aria-describedby"?: string; "aria-invalid"?: boolean; required?: boolean };

/** Renders the label, the single `children` control, the help text and the inline error. */
export default function FormField({
  label,
  required = false,
  help,
  error,
  children,
}: Readonly<{
  label: string;
  /** Adds the visible "required" marker and tells assistive technology the field is required. */
  required?: boolean;
  help?: ReactNode;
  /** Inline validation message; announced and tied to the control. */
  error?: string | null;
  children: ReactElement<ControlProps>;
}>) {
  const autoId = useId();
  const controlId = children.props.id ?? autoId;
  const helpId = `${controlId}-help`;
  const errorId = `${controlId}-error`;
  const describedBy =
    [error ? errorId : undefined, help ? helpId : undefined].filter(Boolean).join(" ") || undefined;
  return (
    <div className={styles.field}>
      <label className={styles.label} htmlFor={controlId}>
        {label}
        {required && (
          <span className={styles.requiredMark} title="Required">
            <span aria-hidden="true"> *</span>
            <span className="visually-hidden"> (required)</span>
          </span>
        )}
      </label>
      {cloneElement(children, {
        id: controlId,
        required: required || undefined,
        "aria-invalid": error ? true : undefined,
        "aria-describedby": describedBy,
      })}
      {help && !error && (
        <p id={helpId} className={styles.helper}>
          {help}
        </p>
      )}
      {error && (
        <p id={errorId} className={styles.errorText} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/**
 * Warns before the tab is closed or reloaded while a form has unsaved edits.
 * `dirty` is true once the user changed something that is not saved yet. Navigation inside the app
 * is not intercepted here (the browser only allows this prompt for leaving the page).
 */
export function useUnsavedChangesWarning(dirty: boolean): void {
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      // Some browsers still require a returnValue to show their generic prompt.
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
}
