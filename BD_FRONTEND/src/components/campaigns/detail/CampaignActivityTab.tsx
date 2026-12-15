"use client";

/**
 * The Activity tab of one campaign: its audit log as a timeline of cards, newest first.
 *
 * Needed because activity belongs to ONE campaign (T-236). It reads the existing campaign activity
 * endpoint (start, pause, resume, edits, approvals; the server already orders it newest first) and
 * words each card from the existing event labels in `activityLabel`. The endpoint returns the actor's
 * email, not a display name, so the email is shown. It does not return sent, bounced or reply
 * events and is not paged by the server, so "Load more" only reveals more of the loaded list.
 */
import { useEffect, useState } from "react";

import Button from "@/components/ui/Button";
import EmptyState from "@/components/ui/EmptyState";
import Skeleton from "@/components/ui/Skeleton";
import {
  getActivityCampaignsCampaignIdActivityGet,
  type ActivityEntry,
} from "@/lib/monitor/api";
import { activityLabel } from "@/lib/monitor/monitor";
import { describeCampaignFailure } from "@/lib/campaigns/campaigns";
import { formatWhen } from "@/lib/outbox/outbox";

const PAGE_SIZE = 20;

/** A small symbol per kind of event; decorative (the sentence says everything). */
function eventIcon(action: string): string {
  if (action.endsWith("started") || action.endsWith("resumed")) return "▶";
  if (action.endsWith("paused")) return "❚❚";
  if (action.includes("approved")) return "✓";
  if (action.includes("rejected")) return "✕";
  if (action.includes("edited")) return "✎";
  if (action.includes("removed")) return "−";
  return "•";
}

/** One event as a sentence: the label, then who did it and the detail when the server sent them. */
function sentence(entry: ActivityEntry): string {
  const who = entry.actor_email ? ` by ${entry.actor_email}` : "";
  const detail = entry.detail ? `: ${entry.detail}` : "";
  return `${activityLabel(entry.action)}${who}${detail}`;
}

/** Renders the timeline. */
export default function CampaignActivityTab({ campaignId }: Readonly<{ campaignId: string }>) {
  const [items, setItems] = useState<ActivityEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState(PAGE_SIZE);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await getActivityCampaignsCampaignIdActivityGet({
          path: { campaign_id: campaignId },
        });
        if (cancelled) return;
        if (result.data) setItems(result.data.items);
        else setError(describeCampaignFailure(result.response?.status, result.error));
      } catch {
        if (!cancelled) setError(describeCampaignFailure(undefined));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [campaignId]);

  if (error) {
    return (
      <p className="notice notice-error" role="alert">
        {error}
      </p>
    );
  }
  if (!items) return <Skeleton label="Loading…" lines={5} />;
  if (items.length === 0) {
    return (
      <div className="card ui-empty-card">
        <EmptyState title="Nothing has happened yet." />
      </div>
    );
  }
  return (
    <section className="camp-timeline-wrap" aria-label="Campaign activity">
      <ol className="camp-timeline">
        {items.slice(0, shown).map((entry) => (
          <li key={`${entry.at}-${entry.action}-${entry.actor_email ?? ""}`} className="camp-timeline-card">
            <p className="camp-timeline-text">{sentence(entry)}</p>
            <p className="camp-timeline-when">
              <span className="camp-timeline-icon" aria-hidden="true">
                {eventIcon(entry.action)}
              </span>
              <time dateTime={entry.at}>{formatWhen(entry.at)}</time>
            </p>
          </li>
        ))}
      </ol>
      {shown < items.length && (
        <Button onClick={() => setShown((count) => count + PAGE_SIZE)}>Load more</Button>
      )}
    </section>
  );
}
