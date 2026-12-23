"use client";

/**
 * The Activity tab of one campaign: its audit log as a timeline of cards, newest first.
 *
 * Needed because activity belongs to ONE campaign (T-236). It reads the campaign timeline endpoint
 * (T-537: recorded events plus derived email, reply and bounce rows, newest first) and shows each
 * card with the server's sentence (`title`) and the actor's name. This first version loads one page
 * and "Load more" only reveals more of it; paging and the group filter are a later step.
 */
import { useEffect, useState } from "react";

import Button from "@/components/ui/Button";
import EmptyState from "@/components/ui/EmptyState";
import Skeleton from "@/components/ui/Skeleton";
import {
  getActivityCampaignsCampaignIdActivityGet,
  type CampaignTimelineEntry,
} from "@/lib/monitor/api";
import { describeCampaignFailure } from "@/lib/campaigns/campaigns";
import { formatWhen } from "@/lib/outbox/outbox";

const PAGE_SIZE = 20;

/** A small symbol per kind of event; decorative (the sentence says everything). */
function eventIcon(kind: string): string {
  if (kind.endsWith("started") || kind.endsWith("resumed")) return "▶";
  if (kind.endsWith("paused")) return "❚❚";
  if (kind.includes("approved")) return "✓";
  if (kind.includes("rejected")) return "✕";
  if (kind.includes("edited")) return "✎";
  if (kind.includes("removed")) return "−";
  return "•";
}

/**
 * One event as a sentence: the server's title, then who did it. Approval rows already name the
 * actor in the title (`details.names_actor`, T-669).
 */
function sentence(entry: CampaignTimelineEntry): string {
  const who = entry.actor_name && !entry.details?.names_actor ? ` by ${entry.actor_name}` : "";
  return `${entry.title}${who}`;
}

/** Renders the timeline. */
export default function CampaignActivityTab({ campaignId }: Readonly<{ campaignId: string }>) {
  const [items, setItems] = useState<CampaignTimelineEntry[] | null>(null);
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
          <li key={entry.id} className="camp-timeline-card">
            <p className="camp-timeline-text">{sentence(entry)}</p>
            <p className="camp-timeline-when">
              <span className="camp-timeline-icon" aria-hidden="true">
                {eventIcon(entry.kind)}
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
