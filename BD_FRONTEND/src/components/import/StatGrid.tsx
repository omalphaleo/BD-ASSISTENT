/**
 * Compact grid of labelled counters for the import progress and report pages (tasks T-177, T-181).
 *
 * Needed so both pages show the same numbers the same way (a value with a label under it)
 * instead of raw bullet points. It displays the numbers it is given and calculates nothing. A stat
 * may carry a download action (the report's per-metric CSV icon in the box corner) and an `open`
 * action that makes the card itself clickable (the Quarantined card opens that import's rows).
 */

/** One counter. `download` adds a corner icon button; it is disabled when the value is 0. */
export type Stat = Readonly<{
  label: string;
  value: number;
  download?: Readonly<{ title: string; disabled?: boolean; onClick: () => void }>;
  /** Makes the whole card clickable; the label becomes the keyboard-reachable button. */
  open?: Readonly<{ title: string; onClick: () => void }>;
  /** Keeps the download icon visible even when `value` is 0 (default: only when value > 0). */
  keepDownload?: boolean;
}>;

/** Renders the stats as a responsive two-or-three column grid, as a description list. */
export default function StatGrid({ stats }: Readonly<{ stats: readonly Stat[] }>) {
  return (
    <dl className="stat-grid">
      {stats.map((stat) => (
        <div
          className={stat.open ? "stat stat-clickable" : "stat"}
          key={stat.label}
          onClick={stat.open?.onClick}
        >
          <div className="stat-top">
            <dd>{stat.value.toLocaleString()}</dd>
            {stat.download && (stat.value > 0 || stat.keepDownload) && (
              <button
                type="button"
                className="stat-download"
                title={stat.download.title}
                aria-label={stat.download.title}
                disabled={stat.download.disabled}
                onClick={(event) => {
                  // The icon must not also open the card behind it.
                  event.stopPropagation();
                  stat.download?.onClick();
                }}
              >
                <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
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
          </div>
          <dt>
            {stat.open ? (
              <button
                type="button"
                className="stat-open"
                aria-label={stat.open.title}
                title={stat.open.title}
                onClick={(event) => {
                  event.stopPropagation();
                  stat.open?.onClick();
                }}
              >
                {stat.label}
              </button>
            ) : (
              stat.label
            )}
          </dt>
        </div>
      ))}
    </dl>
  );
}
