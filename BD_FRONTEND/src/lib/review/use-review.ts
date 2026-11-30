"use client";

/**
 * Data hooks for the review screens (task M4-B5).
 *
 * Needed so the screens only say "show me the queue" or "show me this sequence" and get the data,
 * an error text and a reload function. The sequence hook asks again every few seconds while the
 * sequence is being written (after a regenerate) and stops when the status changes or the screen
 * goes away. Calls the generated client through `lib/review/api.ts`; holds no rule.
 */
import { useCallback, useEffect, useState } from "react";

import {
  getSequenceSequencesSequenceIdGet,
  listSequencesSequencesGet,
  type SequenceDetail,
  type SequenceSummary,
} from "@/lib/review/api";
import { describeReviewFailure, QUEUE_LIMIT, REVIEW_POLL_INTERVAL_MS } from "@/lib/review/review";

/** What the queue screen needs from its hook. */
export type QueueView = Readonly<{
  items: SequenceSummary[];
  total: number;
  error: string | null;
  loading: boolean;
  reload: () => void;
}>;

type QueueState = Readonly<{ items: SequenceSummary[]; total: number; error: string | null }>;

/** Loads the review queue (optionally one campaign's), up to the server's page limit. */
export function useReviewQueue(campaignId?: string): QueueView {
  const [reloadCount, setReloadCount] = useState(0);
  const [state, setState] = useState<QueueState | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await listSequencesSequencesGet({
          query: { campaign_id: campaignId, limit: QUEUE_LIMIT, offset: 0 },
        });
        if (cancelled) return;
        if (result.data) {
          setState({ items: result.data.items, total: result.data.total, error: null });
        } else {
          setState({
            items: [],
            total: 0,
            error: describeReviewFailure(result.response?.status, result.error),
          });
        }
      } catch {
        if (!cancelled) setState({ items: [], total: 0, error: describeReviewFailure(undefined) });
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [campaignId, reloadCount]);

  const reload = useCallback(() => setReloadCount((count) => count + 1), []);
  return {
    items: state?.items ?? [],
    total: state?.total ?? 0,
    error: state?.error ?? null,
    loading: state === null,
    reload,
  };
}

/** What the sequence screen needs from its hook. */
export type SequenceView = Readonly<{
  detail: SequenceDetail | null;
  error: string | null;
  loading: boolean;
  /** Replaces the shown sequence with the server's answer to an action (no extra request). */
  setDetail: (detail: SequenceDetail) => void;
  reload: () => void;
}>;

/** Loads one sequence and keeps it fresh while it is being written. */
export function useSequence(sequenceId: string): SequenceView {
  const [reloadCount, setReloadCount] = useState(0);
  const [detail, setDetail] = useState<SequenceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const generating = detail?.summary.status === "generating";

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await getSequenceSequencesSequenceIdGet({
          path: { sequence_id: sequenceId },
        });
        if (cancelled) return;
        if (result.data) {
          setDetail(result.data);
          setError(null);
        } else {
          setError(describeReviewFailure(result.response?.status, result.error));
        }
      } catch {
        if (!cancelled) setError(describeReviewFailure(undefined));
      }
      if (!cancelled) setLoading(false);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [sequenceId, reloadCount]);

  useEffect(() => {
    if (!generating) return;
    const timer = window.setInterval(
      () => setReloadCount((count) => count + 1),
      REVIEW_POLL_INTERVAL_MS,
    );
    return () => window.clearInterval(timer);
  }, [generating]);

  const reload = useCallback(() => setReloadCount((count) => count + 1), []);
  return { detail, error, loading, setDetail, reload };
}
