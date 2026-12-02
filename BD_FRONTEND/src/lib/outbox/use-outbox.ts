"use client";

/**
 * Data hooks for the Outbox list and detail screens (task M5-A8).
 *
 * Needed so the screens only say "show me this page" and get the data, an error text and a reload
 * function. There is no automatic polling: a visible Refresh button reloads (approved in the A8
 * plan). Calls the generated client through `lib/outbox/api.ts`; holds no rule.
 */
import { useCallback, useEffect, useState } from "react";

import {
  getOutboxMessageOutboxMessageIdGet,
  listCampaignsCampaignsGet,
  listOutboxOutboxGet,
  type CampaignListResponse,
  type OutboxDetail,
  type OutboxListResponse,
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
