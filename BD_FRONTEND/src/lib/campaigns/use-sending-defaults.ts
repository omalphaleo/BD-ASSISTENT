"use client";

/**
 * Loads the global sending settings a new campaign inherits (T-358).
 *
 * Needed so the "Customize settings for this campaign" card starts from the real global values
 * instead of blanks. The server decides what the defaults are (GET /campaigns/sending-defaults);
 * this only fetches them once and keeps the answer.
 */
import { useEffect, useState } from "react";

import { getSendingDefaultsCampaignsSendingDefaultsGet } from "@/lib/campaigns/api";
import {
  toOverrideDraft,
  type OverrideDraft,
} from "@/lib/campaigns/setting-override";

export type SendingDefaultsState = Readonly<{
  /** The global values as input text, or null while loading or when they could not be read. */
  draft: OverrideDraft | null;
  /** The global cadence as days from launch (for a summary line), or null. */
  dayOffsets: number[] | null;
  failed: boolean;
}>;

/** Fetches the defaults once when the component mounts. */
export function useSendingDefaults(): SendingDefaultsState {
  const [state, setState] = useState<SendingDefaultsState>({
    draft: null,
    dayOffsets: null,
    failed: false,
  });
  useEffect(() => {
    let cancelled = false;
    getSendingDefaultsCampaignsSendingDefaultsGet()
      .then((result) => {
        if (cancelled) return;
        if (result.data) {
          setState({
            draft: toOverrideDraft(result.data.global_settings),
            dayOffsets: result.data.global_day_offsets,
            failed: false,
          });
        } else setState({ draft: null, dayOffsets: null, failed: true });
      })
      .catch(() => {
        if (!cancelled)
          setState({ draft: null, dayOffsets: null, failed: true });
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return state;
}
