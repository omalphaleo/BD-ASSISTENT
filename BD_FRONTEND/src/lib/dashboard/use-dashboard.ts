"use client";

/**
 * Data hook for the dashboard page and the notification bell (task M5-A10).
 *
 * Needed so each screen only says "load this" and gets the data, an error text, a loading flag
 * and a reload function. There is no polling (approved in the A10 plan, decision 4): the page has
 * a Refresh button and the bell reloads when it is opened and after navigation. Calls whatever
 * generated function the screen passes in; holds no rule.
 */
import { useCallback, useEffect, useState } from "react";

import { describeDashboardFailure } from "@/lib/dashboard/dashboard";

/** `forReload` is the reload counter value the answer belongs to, so a newer request shows as refreshing. */
type Loaded<T> = Readonly<{ data: T | null; error: string | null; forReload: number }>;

/** A data result for the screens: `loading` is true until the first answer or failure. */
export type DashboardView<T> = Readonly<{
  data: T | null;
  error: string | null;
  loading: boolean;
  /** True while a reload is in flight; the previous `data` stays available meanwhile. */
  refreshing: boolean;
  reload: () => void;
}>;

/** Loads with `fetcher` on mount, whenever `key` changes and after every `reload()`. */
export function useDashboardLoaded<T>(
  key: string,
  fetcher: () => Promise<{ data?: T; response?: Response }>,
): DashboardView<T> {
  const [reloadCount, setReloadCount] = useState(0);
  const [loaded, setLoaded] = useState<Loaded<T> | null>(null);

  useEffect(() => {
    let cancelled = false;
    const requested = reloadCount;
    async function load() {
      try {
        const result = await fetcher();
        if (cancelled) return;
        setLoaded({
          data: result.data ?? null,
          error: result.data ? null : describeDashboardFailure(result.response?.status),
          forReload: requested,
        });
      } catch {
        // No answer at all: a fixed message, no details.
        if (!cancelled) setLoaded({ data: null, error: describeDashboardFailure(undefined), forReload: requested });
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
    // `fetcher` is rebuilt every render; `key` and a reload are the only triggers.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, reloadCount]);

  const reload = useCallback(() => setReloadCount((count) => count + 1), []);
  return {
    data: loaded?.data ?? null,
    error: loaded?.error ?? null,
    loading: loaded === null,
    refreshing: loaded !== null && loaded.forReload !== reloadCount,
    reload,
  };
}
