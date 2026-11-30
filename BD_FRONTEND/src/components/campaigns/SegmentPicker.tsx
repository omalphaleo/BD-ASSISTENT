"use client";

/**
 * Lets the rep choose the saved segment a campaign starts from (task M4-B2, step "Leads").
 *
 * Needed because a campaign starts from a saved segment (the server resolves it into people and
 * checks eligibility). The list is the server's own: the rep's segments plus the ones colleagues
 * shared, with segments whose stored filters no longer work shown but not selectable. To use a
 * new filter combination the rep saves it as a segment on the Leads page first (a link is
 * shown). Holds no rule.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import { listSegmentsSegmentsGet, type SegmentResponse } from "@/lib/campaigns/api";
import { describeSegmentFailure, groupSegments, ownerLabel } from "@/lib/search/segments";

/** Renders the segments as radio buttons; `onChange` gets the chosen segment id. */
export default function SegmentPicker({
  value,
  onChange,
}: Readonly<{ value: string; onChange: (segmentId: string) => void }>) {
  const [segments, setSegments] = useState<SegmentResponse[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await listSegmentsSegmentsGet();
        if (cancelled) return;
        if (result.data) setSegments(result.data.items);
        else setError(describeSegmentFailure(result.response?.status));
      } catch {
        if (!cancelled) setError(describeSegmentFailure(undefined));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  const groups = groupSegments(segments ?? []);
  const rows = [...groups.editable, ...groups.sharedByOthers];

  return (
    <fieldset>
      <legend>Leads: choose a saved segment</legend>
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {segments === null && !error && <p aria-live="polite">Loading segments…</p>}
      {segments !== null && rows.length === 0 && (
        <p>
          You have no saved segments yet. <Link href="/leads">Open Leads</Link>, search, and save
          the filters as a segment, then come back.
        </p>
      )}
      {rows.map((segment) => (
        <label key={segment.id} className="field">
          <span>
            <input
              type="radio"
              name="segment"
              value={segment.id}
              checked={value === segment.id}
              disabled={!segment.filters_valid}
              onChange={() => onChange(segment.id)}
            />{" "}
            {segment.name}{" "}
            <span className="muted">
              ({segment.can_edit ? "yours" : `shared by ${ownerLabel(segment)}`}
              {segment.filters_valid ? "" : ", filters no longer valid"})
            </span>
          </span>
        </label>
      ))}
      {rows.length > 0 && (
        <p className="muted">
          Need a different set of leads? <Link href="/leads">Save a search as a segment</Link> on
          the Leads page first.
        </p>
      )}
    </fieldset>
  );
}
