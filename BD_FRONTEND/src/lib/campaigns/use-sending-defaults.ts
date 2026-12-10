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
  type OverrideRuleContext,
} from "@/lib/campaigns/setting-override";

export type SendingDefaultsState = Readonly<{
  /** The global values as input text, or null while loading or when they could not be read. */
  draft: OverrideDraft | null;
  /** The global cadence as days from launch (for a summary line), or null. */
  dayOffsets: number[] | null;
  /** Ranges, minimum gap and contact limit the live checks use, or null while loading. */
  context: OverrideRuleContext | null;
  failed: boolean;
}>;

/** Fetches the defaults once when the component mounts. */
export function useSendingDefaults(): SendingDefaultsState {
  const [state, setState] = useState<SendingDefaultsState>({
    draft: null,
    dayOffsets: null,
    context: null,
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
            context: {
              minGapDays: result.data.min_gap_business_days,
              maxEmails: result.data.person_contact_limit,
              bounds: result.data.bounds,
            },
            failed: false,
          });
        } else setState({ draft: null, dayOffsets: null, context: null, failed: true });
      })
      .catch(() => {
        if (!cancelled)
          setState({ draft: null, dayOffsets: null, context: null, failed: true });
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return state;
}
