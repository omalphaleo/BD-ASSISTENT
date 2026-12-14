"use client";

/**
 * The shared Tooltip: a short text bubble that opens on hover AND on keyboard focus.
 *
 * Needed because the native `title` attribute never appears for keyboard users (WCAG 1.4.13), yet
 * icon buttons and truncated text need a visible explanation. The bubble is linked to its trigger
 * with aria-describedby, stays open while the pointer is over it, and Escape dismisses it.
 */
import { cloneElement, useId, useState, type ReactElement } from "react";

import styles from "@/components/ui/ui.module.css";

/** Wraps one focusable `children` element; `text` is the bubble content. */
export default function Tooltip({
  text,
  children,
  disabled = false,
  align = "start",
  placement = "above",
}: Readonly<{
  /** The bubble content; empty keeps the wrapper but shows nothing (a stable tree for a reason that comes and goes). */
  text: string;
  /** The trigger: it must be able to take focus (a button, a link or an element with tabIndex). */
  children: ReactElement<{ "aria-describedby"?: string }>;
  /** Renders the trigger alone, for example when the text is not truncated after all. */
  disabled?: boolean;
  /** "end" opens the bubble towards the left, for a trigger at the right edge of the page. */
  align?: "start" | "end";
  /** "below" opens under the trigger, for a trigger at the top of the page. */
  placement?: "above" | "below";
}>) {
  const id = useId();
  const [open, setOpen] = useState(false);
  if (disabled) return children;
  const trigger = cloneElement(children, { "aria-describedby": open ? id : undefined });
  return (
    <span
      className={styles.tooltipHost}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
      onKeyDown={(event) => {
        if (event.key === "Escape") setOpen(false);
      }}
    >
      {trigger}
      {open && text && (
        <span
          role="tooltip"
          id={id}
          className={[styles.tooltip, align === "end" ? styles.tooltipEnd : "", placement === "below" ? styles.tooltipBelow : ""]
            .filter(Boolean)
            .join(" ")}
        >
          {text}
        </span>
      )}
    </span>
  );
}
