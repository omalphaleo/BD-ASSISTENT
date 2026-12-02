"use client";

/**
 * Data hook for the admin sending screens (task M5-A9).
 *
 * Needed so each panel only says "load this" and gets the data, an error text and a reload
 * function. No polling: after a save the panel reloads or uses the answer of the save itself.
 * Calls whatever generated function the panel passes in; holds no rule.
 */
import { useCallback, useEffect, useState } from "react";

import { describeAdminReadFailure } from "@/lib/admin/sending";

type Loaded<T> = Readonly<{ data: T | null; error: string | null }>;

/** A data result for the panels: `loading` is true until the first answer or failure. */
export type AdminView<T> = Readonly<{
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
  /** Changes with every reload: use it as a React `key` to restart an editor from fresh data. */
  generation: number;
}>;

/** Loads with `fetcher` on mount and after every `reload()`. */
export function useAdminLoaded<T>(
  fetcher: () => Promise<{ data?: T; response?: Response }>,
): AdminView<T> {
  const [reloadCount, setReloadCount] = useState(0);
  const [loaded, setLoaded] = useState<Loaded<T> | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await fetcher();
        if (cancelled) return;
        setLoaded({
          data: result.data ?? null,
          error: result.data ? null : describeAdminReadFailure(result.response?.status),
        });
      } catch {
        // No answer at all: a fixed message, no details.
        if (!cancelled) setLoaded({ data: null, error: describeAdminReadFailure(undefined) });
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
    // `fetcher` is rebuilt every render; a reload is the only trigger after the first load.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reloadCount]);

  const reload = useCallback(() => {
    setLoaded(null);
    setReloadCount((count) => count + 1);
  }, []);
  return {
    data: loaded?.data ?? null,
    error: loaded?.error ?? null,
    loading: loaded === null,
    reload,
    generation: reloadCount,
  };
}
