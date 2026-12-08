"use client";

/**
 * Data hook for the campaign detail screen (task M4-B2).
 *
 * Needed so the screen only says "show me this campaign" and gets the campaign, one page of its
 * leads, an error text and a reload function. While the server is still drafting (status
 * "generating", or in review or waiting for approval so approval changes show up) it asks again every few seconds,
 * and stops as soon as the status changes or the screen goes away. Calls the generated client through `lib/campaigns/api.ts`; holds no rule.
 */
import { useCallback, useEffect, useState } from "react";

import {
  getCampaignCampaignsCampaignIdGet,
  listCampaignLeadsCampaignsCampaignIdLeadsGet,
  type CampaignLeadListResponse,
  type CampaignResponse,
} from "@/lib/campaigns/api";
import {
  APPROVAL_POLL_INTERVAL_MS,
  describeCampaignFailure,
  isDrafting,
  LEAD_PAGE_SIZE,
  POLL_INTERVAL_MS,
} from "@/lib/campaigns/campaigns";

/** What the detail screen needs from the hook. */
export type CampaignView = Readonly<{
  campaign: CampaignResponse | null;
  leads: CampaignLeadListResponse | null;
  /** Failure text of the latest load, or null when it worked. */
  error: string | null;
  /** True until the first answer (or failure) has arrived; later reloads do not flash it. */
  loading: boolean;
  offset: number;
  setOffset: (offset: number) => void;
  /** Loads again now (after a submit or a retry). */
  reload: () => void;
}>;

type Loaded = Readonly<{
  campaign: CampaignResponse | null;
  leads: CampaignLeadListResponse | null;
  error: string | null;
}>;

/** Loads one campaign and a page of its leads, and keeps them fresh while it is drafting. */
export function useCampaign(campaignId: string): CampaignView {
  const [offset, setOffset] = useState(0);
  const [reloadCount, setReloadCount] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const [detail, leads] = await Promise.all([
          getCampaignCampaignsCampaignIdGet({ path: { campaign_id: campaignId } }),
          listCampaignLeadsCampaignsCampaignIdLeadsGet({
            path: { campaign_id: campaignId },
            query: { limit: LEAD_PAGE_SIZE, offset },
          }),
        ]);
        if (cancelled) return;
        if (detail.data && leads.data) {
          setLoaded({ campaign: detail.data, leads: leads.data, error: null });
          return;
        }
        const failed = detail.data ? leads : detail;
        setLoaded((previous) => ({
          campaign: previous?.campaign ?? null,
          leads: previous?.leads ?? null,
          error: describeCampaignFailure(failed.response?.status, failed.error),
        }));
      } catch {
        // No answer at all: a fixed message, no details.
        if (cancelled) return;
        setLoaded((previous) => ({
          campaign: previous?.campaign ?? null,
          leads: previous?.leads ?? null,
          error: describeCampaignFailure(undefined),
        }));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [campaignId, offset, reloadCount]);

  const status = loaded?.campaign?.status;
  const drafting = isDrafting(status);
  // While a campaign is in review or waiting for approval the rep's and the admin's pages must
  // show the same per-lead approval state (T-222, T-224): ask again every few seconds and when
  // the tab gets focus back.
  const awaitingReview = status === "awaiting_review" || status === "waiting_for_approval";
  useEffect(() => {
    if (!drafting && !awaitingReview) return;
    const bump = () => setReloadCount((count) => count + 1);
    const timer = setInterval(bump, drafting ? POLL_INTERVAL_MS : APPROVAL_POLL_INTERVAL_MS);
    if (awaitingReview) window.addEventListener("focus", bump);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", bump);
    };
  }, [drafting, awaitingReview]);

  const reload = useCallback(() => setReloadCount((count) => count + 1), []);
  return {
    campaign: loaded?.campaign ?? null,
    leads: loaded?.leads ?? null,
    error: loaded?.error ?? null,
    loading: loaded === null,
    offset,
    setOffset,
    reload,
  };
}
