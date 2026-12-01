/**
 * Compact grid of labelled counters for the import progress and report pages (tasks T-177, T-181).
 *
 * Needed so both pages show the same numbers the same way (a value with a label under it)
 * instead of raw bullet points. It displays the numbers it is given and calculates nothing. A stat
 * may carry a download action; the report uses it for the per-metric CSV icon in the box corner.
 */

/** One counter. `download` adds a corner icon button; it is disabled when the value is 0. */
export type Stat = Readonly<{
  label: string;
  value: number;
  download?: Readonly<{ title: string; disabled?: boolean; onClick: () => void }>;
}>;

/** Renders the stats as a responsive two-or-three column grid, as a description list. */
export default function StatGrid({ stats }: Readonly<{ stats: readonly Stat[] }>) {
  return (
    <dl className="stat-grid">
      {stats.map((stat) => (
        <div className="stat" key={stat.label}>
          <div className="stat-top">
            <dd>{stat.value.toLocaleString()}</dd>
            {stat.download && stat.value > 0 && (
              <button
                type="button"
                className="stat-download"
                title={stat.download.title}
                aria-label={stat.download.title}
                disabled={stat.download.disabled}
                onClick={stat.download.onClick}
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
          <dt>{stat.label}</dt>
        </div>
      ))}
    </dl>
  );
}
