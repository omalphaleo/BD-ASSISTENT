"use client";

/**
 * The shared SegmentedControl: a small group of mutually exclusive options (a view switch, a unit).
 *
 * Needed so "choose one of a few" always looks and behaves the same, distinct from Tabs (which
 * switch whole sections). It is a radio group: one tab stop, arrow keys move and select, and the
 * chosen option has aria-checked. Counts can follow a label the same way as on Tabs.
 */
import { useRef, type KeyboardEvent, type ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

export type SegmentOption = Readonly<{ id: string; label: ReactNode; count?: number }>;

/** Renders the options; the caller owns the chosen id and what changing it does. */
export default function SegmentedControl({
  label,
  options,
  value,
  onChange,
  size = "md",
}: Readonly<{
  /** Accessible name of the group, for example "View". */
  label: string;
  options: readonly SegmentOption[];
  value: string;
  onChange: (id: string) => void;
  /** "lg": taller segments of one equal width (status tabs in a card header). */
  size?: "md" | "lg";
}>) {
  const refs = useRef<Array<HTMLButtonElement | null>>([]);

  function onKeyDown(event: KeyboardEvent, index: number) {
    const last = options.length - 1;
    const next =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? (index + 1) % options.length
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? (index - 1 + options.length) % options.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? last
              : null;
    if (next === null) return;
    event.preventDefault();
    refs.current[next]?.focus();
    onChange(options[next].id);
  }

  return (
    <div role="radiogroup" aria-label={label} className={`${styles.segmented} ${size === "lg" ? styles.segmentedLarge : ""}`.trim()}>
      {options.map((option, index) => {
        const checked = option.id === value;
        return (
          <button
            key={option.id}
            ref={(element) => {
              refs.current[index] = element;
            }}
            type="button"
            role="radio"
            aria-checked={checked}
            tabIndex={checked ? 0 : -1}
            className={`${styles.segment} ${checked ? styles.segmentOn : ""}`.trim()}
            onClick={() => onChange(option.id)}
            onKeyDown={(event) => onKeyDown(event, index)}
          >
            {option.label}
            {option.count !== undefined && (
              <span className={styles.tabCount}>{option.count.toLocaleString("en-US")}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
