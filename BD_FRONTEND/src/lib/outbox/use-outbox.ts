"use client";

/**
 * Data hooks for the Outbox list and detail screens (task M5-A8).
 *
 * Needed so the screens only say "show me this page" and get the data, an error text and a reload
 * function. The campaign operation tables poll through `useAutoRefresh` (every 30 s while the tab
 * is visible and work is pending); the Outbox list keeps its Refresh button. Calls the generated client through `lib/outbox/api.ts`; holds no rule.
 */
import { useCallback, useEffect, useState } from "react";

import {
  getOutboxMessageOutboxMessageIdGet,
  listCampaignsCampaignsGet,
  listOutboxOutboxGet,
  type CampaignListResponse,
  type OutboxDetail,
  type OutboxListResponse,
  type OutreachMessageStatus,
} from "@/lib/outbox/api";
import {
  describeOutboxFailure,
  OUTBOX_PAGE_SIZE,
  type OutboxFilters,
} from "@/lib/outbox/outbox";

type Loaded<T> = Readonly<{ data: T | null; error: string | null }>;

/** A data result for the screens: `loading` is true until the first answer or failure. */
export type OutboxView<T> = Readonly<{
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}>;

/** Milliseconds between automatic refreshes of the campaign operation tables. */
export const AUTO_REFRESH_MS = 30_000;

/**
 * Calls `reload` every 30 s while `active` and the browser tab is visible.
 *
 * Pauses while the tab is hidden and reloads once as soon as it becomes visible again; the
 * interval and the listener are removed on unmount or when `active` turns false.
 */
export function useAutoRefresh(reload: () => void, active: boolean): void {
  useEffect(() => {
    if (!active) return;
    let timer: ReturnType<typeof setInterval> | null = null;
    const stop = () => {
      if (timer !== null) clearInterval(timer);
      timer = null;
    };
    const start = () => {
      timer ??= setInterval(reload, AUTO_REFRESH_MS);
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        reload();
        start();
      } else {
        stop();
      }
    };
    if (document.visibilityState === "visible") start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [reload, active]);
}

/** Loads with `fetcher` whenever `key` or a reload changes; shared by the hooks below and the operation panel. */
export function useLoaded<T>(
  key: string,
  fetcher: () => Promise<{ data?: T; response?: Response }>,
): OutboxView<T> {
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
          error: result.data
            ? null
            : describeOutboxFailure(result.response?.status),
        });
      } catch {
        // No answer at all: a fixed message, no details.
        if (!cancelled)
          setLoaded({ data: null, error: describeOutboxFailure(undefined) });
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
    // `fetcher` is rebuilt every render; `key` stands for everything it depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, reloadCount]);

  const reload = useCallback(() => setReloadCount((count) => count + 1), []);
  return {
    data: loaded?.data ?? null,
    error: loaded?.error ?? null,
    loading: loaded === null,
    reload,
  };
}

/** One page of the Outbox for the filters. */
export function useOutboxList(
  filters: OutboxFilters,
): OutboxView<OutboxListResponse> {
  return useLoaded(JSON.stringify(filters), () =>
    listOutboxOutboxGet({
      query: {
        campaign_id: filters.campaign,
        status: filters.status,
        step: filters.step,
        date_from: filters.dateFrom,
        date_to: filters.dateTo,
        limit: OUTBOX_PAGE_SIZE,
        offset: filters.page * OUTBOX_PAGE_SIZE,
      },
    }),
  );
}

/** One sent email as the recipient would see it. */
export function useOutboxDetail(messageId: string): OutboxView<OutboxDetail> {
  return useLoaded(messageId, () =>
    getOutboxMessageOutboxMessageIdGet({ path: { message_id: messageId } }),
  );
}

/** The campaigns the user may see, for the filter dropdown. */
export function useCampaignOptions(): OutboxView<CampaignListResponse> {
  return useLoaded("campaigns", () => listCampaignsCampaignsGet());
}

/**
 * The real number of emails for each status tab (T-253), from the same list endpoint with a page
 * size of one: the answer's `total` is the count for the campaign and dates chosen, so the tabs
 * never show invented numbers. `null` while a count is loading or failed.
 */
export function useOutboxCounts(
  filters: OutboxFilters,
  refreshKey: number,
): Readonly<Record<"all" | "planned" | "sent" | "failed", number | null>> {
  const useCount = (status: OutreachMessageStatus | undefined) =>
    useLoaded(JSON.stringify({ ...filters, status, page: 0, refreshKey }), () =>
      listOutboxOutboxGet({
        query: {
          campaign_id: filters.campaign,
          status,
          step: filters.step,
          date_from: filters.dateFrom,
          date_to: filters.dateTo,
          limit: 1,
          offset: 0,
        },
      }),
    ).data?.total ?? null;
  return {
    all: useCount(undefined),
    planned: useCount("planned"),
    sent: useCount("sent"),
    failed: useCount("failed"),
  };
}
