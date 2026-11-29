/**
 * Small data-loading hook shared by the content screens (task M4-A5).
 *
 * Needed so every content screen loads, shows "Loading", shows the server's refusal and can
 * reload after a change without repeating the same effect and cancellation code. It only calls
 * the function it is given and turns a failed answer into a readable message; it holds no rules.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { describeContentFailure } from "@/lib/content/messages";

/** The part of a generated-client answer this hook reads. */
export type LoadResult<T> = {
  data?: T;
  error?: unknown;
  response?: { status: number };
};

type Loaded<T> = Readonly<{ key: string; data: T | null; error: string | null }>;

/** What the hook gives back to the screen. */
export type LoadState<T> = {
  data: T | null;
  error: string | null;
  loading: boolean;
  /** Loads again (after a change, or when the person asks to refresh). */
  reload: () => void;
};

/**
 * Loads once on mount and again whenever `reload()` or `refreshKey` changes.
 *
 * Args:
 *   fetcher: Performs the API call. It may be a new function on every render.
 *   refreshKey: Any value; a change loads again (for example the selected status tab).
 */
export function useLoad<T>(fetcher: () => Promise<LoadResult<T>>, refreshKey = ""): LoadState<T> {
  const [round, setRound] = useState(0);
  const [loaded, setLoaded] = useState<Loaded<T> | null>(null);
  const requestKey = `${round}|${refreshKey}`;
  // The latest fetcher, so an inline arrow does not retrigger the effect on every render.
  const fetcherRef = useRef(fetcher);
  useEffect(() => {
    fetcherRef.current = fetcher;
  });

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const result = await fetcherRef.current();
      if (cancelled) return;
      setLoaded({
        key: requestKey,
        data: result.data ?? null,
        error: result.data ? null : describeContentFailure(result.response?.status, result.error),
      });
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [requestKey]);

  const reload = useCallback(() => setRound((count) => count + 1), []);
  // `loading` is true while the newest request has not answered yet.
  const loading = loaded === null || loaded.key !== requestKey;
  return { data: loaded?.data ?? null, error: loaded?.error ?? null, loading, reload };
}
