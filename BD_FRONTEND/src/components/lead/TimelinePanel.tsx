"use client";

/**
 * The timeline of one lead, newest first, with a "Show more" button (task M3-B5).
 *
 * Needed so the lead page shows what happened to the lead (imported, merged, flagged, noted,
 * assigned) in one list. It only calls the generated client and shows the server's answer.
 */
import { useEffect, useState } from "react";

import { getTimelinePeoplePersonIdTimelineGet, type TimelineEntryResponse } from "@/lib/api-client";
import { describeEvent } from "@/lib/lead/record";
import { formatDate } from "@/lib/optouts/optouts";
import { describeReviewFailure } from "@/lib/quality/review";

const PAGE_SIZE = 50;

type Props = Readonly<{ personId: string }>;

/** Renders the events and a button that loads the next page. */
export default function TimelinePanel({ personId }: Props) {
  const [items, setItems] = useState<TimelineEntryResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function loadPage(offset: number) {
    const result = await getTimelinePeoplePersonIdTimelineGet({
      path: { person_id: personId },
      query: { limit: PAGE_SIZE, offset },
    });
    if (!result.data) {
      setError(describeReviewFailure(result.response?.status, result.error));
      return null;
    }
    setError(null);
    return result.data;
  }

  useEffect(() => {
    let cancelled = false;
    async function first() {
      const data = await loadPage(0);
      if (cancelled) return;
      if (data) {
        setItems(data.items);
        setTotal(data.total);
      }
      setLoadedFor(personId);
    }
    void first();
    return () => {
      cancelled = true;
    };
    // loadPage only reads personId, which is already a dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [personId]);

  async function showMore() {
    setBusy(true);
    const data = await loadPage(items.length);
    setBusy(false);
    if (data) {
      setItems([...items, ...data.items]);
      setTotal(data.total);
    }
  }

  const loading = loadedFor !== personId;

  return (
    <section aria-label="Timeline">
      <h2>Timeline</h2>
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {loading && <p aria-live="polite">Loading…</p>}
      {!loading && !error && items.length === 0 && <p>Nothing has happened to this lead yet.</p>}
      {items.length > 0 && (
        <ul className="timeline-list">
          {items.map((event) => (
            <li key={event.id}>
              {formatDate(event.occurred_at)} · {describeEvent(event.event_type, event.detail)}
              {event.actor_email ? ` · ${event.actor_email}` : ""}
            </li>
          ))}
        </ul>
      )}
      {items.length < total && (
        <button className="button button-secondary" type="button" disabled={busy} onClick={() => void showMore()}>
          Show more
        </button>
      )}
    </section>
  );
}
