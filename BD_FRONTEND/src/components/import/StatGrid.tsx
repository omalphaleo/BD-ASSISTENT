/**
 * Compact grid of labelled counters for the import progress and report pages (task T-177).
 *
 * Needed so both pages show the same numbers the same way (a value with a label under it)
 * instead of raw bullet points. It displays the numbers it is given and calculates nothing.
 */

export type Stat = Readonly<{ label: string; value: number }>;

/** Renders the stats as a responsive two-or-three column grid, as a description list. */
export default function StatGrid({ stats }: Readonly<{ stats: readonly Stat[] }>) {
  return (
    <dl className="stat-grid">
      {stats.map((stat) => (
        <div className="stat" key={stat.label}>
          <dd>{stat.value.toLocaleString()}</dd>
          <dt>{stat.label}</dt>
        </div>
      ))}
    </dl>
  );
}
