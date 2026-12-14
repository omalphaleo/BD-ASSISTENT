/**
 * The shared Button (and its link look-alike) with primary, secondary, tertiary, warning and danger variants.
 *
 * Needed so every page uses one button hierarchy, height scale (sm 32px / md 40px) and radius
 * instead of per-page classes. Pages import it; the styles live in ui.module.css.
 */
import type { ComponentProps, ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/** "warning" is for actions that need care but can be undone; "danger" is for destructive ones. */
export type ButtonVariant = "primary" | "secondary" | "tertiary" | "warning" | "danger";
export type ControlSize = "sm" | "md";

/** Class names for a button look; also used by links that must look like a button. */
export function buttonClass(variant: ButtonVariant = "secondary", size: ControlSize = "md"): string {
  return `${styles.button} ${styles[variant]} ${size === "sm" ? styles.sizeSm : styles.sizeMd}`;
}

type Props = Readonly<
  ComponentProps<"button"> & {
    variant?: ButtonVariant;
    size?: ControlSize;
    /** Shows a spinner and blocks clicks while work is in progress. */
    loading?: boolean;
    /** Tooltip explaining why the button is disabled, shown on hover while it is disabled. */
    disabledReason?: string;
    children: ReactNode;
  }
>;

/** Renders a `<button>`; defaults to type="button" so it never submits a form by accident. */
export default function Button({
  variant = "secondary",
  size = "md",
  loading = false,
  disabledReason,
  disabled,
  type = "button",
  title,
  children,
  className,
  ...rest
}: Props) {
  const isDisabled = Boolean(disabled) || loading;
  return (
    <button
      {...rest}
      type={type}
      className={`${buttonClass(variant, size)} ${className ?? ""}`.trim()}
      disabled={isDisabled}
      aria-busy={loading || undefined}
      title={isDisabled && disabledReason ? disabledReason : title}
    >
      {loading && <span className={styles.spinner} aria-hidden="true" />}
      {children}
    </button>
  );
}
