/**
 * Compact grid of labelled counters for the import progress and report pages (tasks T-177, T-181).
 *
 * Needed so both pages show the same numbers the same way (a value with a label under it)
 * instead of raw bullet points. It displays the numbers it is given and calculates nothing. A stat
 * may carry a download action (the report's per-metric CSV icon in the box corner) and an `open`
 * action that makes the card itself clickable. A card whose value is 0 is disabled (T-222): muted,
 * not clickable, not reachable by keyboard, aria-disabled, a "No rows" tooltip and a disabled
 * download icon.
 */

/** One counter. `download` adds a corner icon button; it is disabled when the value is 0. */
export type Stat = Readonly<{
  label: string;
  value: number;
  download?: Readonly<{ title: string; disabled?: boolean; onClick: () => void }>;
  /** Makes the whole card clickable; the label becomes the keyboard-reachable button. */
  open?: Readonly<{ title: string; onClick: () => void }>;
}>;

/** Renders the stats as a responsive two-or-three column grid, as a description list. */
export default function StatGrid({ stats }: Readonly<{ stats: readonly Stat[] }>) {
  return (
    <dl className="stat-grid">
      {stats.map((stat) => {
        // Only cards that can act (open or download) become disabled at 0; plain counters stay.
        const disabled = stat.value === 0 && Boolean(stat.open ?? stat.download);
        const open = disabled ? undefined : stat.open;
        return (
        <div
          className={`stat${open ? " stat-clickable" : ""}${disabled ? " stat-disabled" : ""}`}
          key={stat.label}
          onClick={open?.onClick}
          aria-disabled={disabled ? "true" : undefined}
          title={disabled ? "No rows" : undefined}
        >
          <div className="stat-top">
            <dd>{stat.value.toLocaleString()}</dd>
            {stat.download && (
              <button
                type="button"
                className="stat-download"
                title={stat.download.title}
                aria-label={stat.download.title}
                disabled={disabled || stat.download.disabled}
                onClick={(event) => {
                  // The icon must not also open the card behind it.
                  event.stopPropagation();
                  if (!disabled) stat.download?.onClick();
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
            {open ? (
              <button
                type="button"
                className="stat-open"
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
