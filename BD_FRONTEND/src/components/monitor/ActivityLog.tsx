/**
 * Collapsible audit and activity log of the execution monitor.
 *
 * Needed so everyone can see when the campaign was started, paused and resumed, who edited an
 * unsent email and which admin approved the changes. The entries come from the server's audit
 * log and the queue, so this list can never disagree with what really happened; the server
 * writes each sentence (`title`), and email text is never shown.
 */
import { formatWhen } from "@/lib/outbox/outbox";
import type { CampaignTimelineEntry, CampaignTimelineResponse } from "@/lib/monitor/api";

export default function ActivityLog({
  activity,
}: Readonly<{ activity: CampaignTimelineResponse | null }>) {
  const items: CampaignTimelineEntry[] = activity?.items ?? [];
  return (
    <details className="card monitor-activity">
      <summary>Audit &amp; activity log ({items.length})</summary>
      {items.length === 0 ? (
        <p className="campaign-empty-note">Nothing has happened yet.</p>
      ) : (
        <ol className="monitor-log">
          {items.map((entry: CampaignTimelineEntry) => (
            <li key={entry.id}>
              <time dateTime={entry.at}>{formatWhen(entry.at)}</time>
              <span className="monitor-log-action">
                {entry.title}
              </span>
              {/* Approval rows already name the actor in the title (T-669). */}
              {!entry.details?.names_actor && (
                <span className="monitor-muted">
                  {entry.actor_name ? `by ${entry.actor_name}` : "System"}
                </span>
              )}
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}
