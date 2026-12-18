/**
 * Totals tiles of the import report (tasks T-177, T-181, restyled T-201).
 *
 * Needed so the report shows its seven counts as tinted tiles (a round icon, the number, the label)
 * with the same behaviour as before. It displays the numbers it is given and calculates nothing. A stat
 * may carry a download action (the round button in the tile's top-right corner) and an `open`
 * action that makes the tile itself clickable. A tile whose value is 0 is disabled (T-222): muted,
 * not clickable, not reachable by keyboard, aria-disabled, a "No rows" tooltip and a disabled
 * download button. Each tile has a `data-stat` attribute for tests.
 */
import type { ReactNode } from "react";

import * as Icons from "@/components/import/ImportProgressIcons";
import styles from "@/components/import/importReport.module.css";

/** Colour family of a tile. */
export type StatTone = "blue" | "green" | "purple" | "amber" | "teal" | "neutral";

const TONE_CLASS: Record<StatTone, string> = {
  blue: styles.toneBlue,
  green: styles.toneGreen,
  purple: styles.tonePurple,
  amber: styles.toneAmber,
  teal: styles.toneTeal,
  neutral: styles.toneNeutral,
};

/** One counter. `download` adds a corner button; it is disabled when the value is 0. */
export type Stat = Readonly<{
  label: string;
  value: number;
  /** Decorative icon in the round badge on top of the tile. */
  icon?: ReactNode;
  tone?: StatTone;
  download?: Readonly<{ title: string; disabled?: boolean; onClick: () => void }>;
  /** Makes the whole tile clickable; the label becomes the keyboard-reachable button. */
  open?: Readonly<{ title: string; onClick: () => void }>;
}>;

/** Renders the stats as a grid of tiles, as a description list. */
export default function StatGrid({ stats }: Readonly<{ stats: readonly Stat[] }>) {
  return (
    <dl className={styles.tiles}>
      {stats.map((stat) => {
        // Only tiles that can act (open or download) become disabled at 0; plain counters stay.
        const disabled = stat.value === 0 && Boolean(stat.open ?? stat.download);
        const open = disabled ? undefined : stat.open;
        const className = [
          styles.tile,
          TONE_CLASS[stat.tone ?? "neutral"],
          open ? styles.tileClickable : "",
          disabled ? styles.tileDisabled : "",
        ]
          .filter(Boolean)
          .join(" ");
        return (
          <div
            className={className}
            data-stat=""
            key={stat.label}
            onClick={open?.onClick}
            aria-disabled={disabled ? "true" : undefined}
            title={disabled ? "No rows" : undefined}
          >
            {stat.icon && <span className={styles.tileIcon} aria-hidden="true">{stat.icon}</span>}
            {stat.download && (
              <button
                type="button"
                className={styles.download}
                title={stat.download.title}
                aria-label={stat.download.title}
                disabled={disabled || stat.download.disabled}
                onClick={(event) => {
                  // The button must not also open the tile behind it.
                  event.stopPropagation();
                  if (!disabled) stat.download?.onClick();
                }}
              >
                <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
                  <path
                    d="M8 2v8m0 0L4.5 6.5M8 10l3.5-3.5M3 13h10"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            )}
            <dd>{stat.value.toLocaleString()}</dd>
            <dt>
              {open ? (
                <button
                  type="button"
                  className={styles.open}
                  aria-label={open.title}
                  title={open.title}
                  onClick={(event) => {
                    event.stopPropagation();
                    open.onClick();
                  }}
                >
                  {stat.label}
                </button>
              ) : (
                stat.label
              )}
            </dt>
          </div>
        );
      })}
    </dl>
  );
}
