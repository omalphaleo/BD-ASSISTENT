/**
 * Collapsible audit and activity log of the execution monitor.
 *
 * Needed so everyone can see when the campaign was started, paused and resumed, who edited an
 * unsent email and which admin approved the changes. The entries come from the server's audit
 * log, so this list can never disagree with what really happened; email text is never shown.
 */
import { formatWhen } from "@/lib/outbox/outbox";
import type { ActivityResponse } from "@/lib/monitor/api";
import { activityLabel } from "@/lib/monitor/monitor";

export default function ActivityLog({
  activity,
}: Readonly<{ activity: ActivityResponse | null }>) {
  const items = activity?.items ?? [];
  return (
    <details className="card monitor-activity">
      <summary>Audit &amp; activity log ({items.length})</summary>
      {items.length === 0 ? (
        <p className="campaign-empty-note">Nothing has happened yet.</p>
      ) : (
        <ol className="monitor-log">
          {items.map((entry) => (
            <li key={`${entry.at}-${entry.action}-${entry.actor_email ?? ""}`}>
              <time dateTime={entry.at}>{formatWhen(entry.at)}</time>
              <span className="monitor-log-action">
                {activityLabel(entry.action)}
              </span>
              <span className="monitor-muted">
                {entry.actor_email ? `by ${entry.actor_email}` : ""}
                {entry.detail ? ` · ${entry.detail}` : ""}
              </span>
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}
