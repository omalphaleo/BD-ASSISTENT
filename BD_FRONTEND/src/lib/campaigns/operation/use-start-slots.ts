"use client";

/**
 * Loads the 15-minute start slots of one day for the Start and Resume dialogs.
 *
 * Needed so the dialog only renders what the server computed: the sending window, the safety
 * buffer, the caps and "no past slots" are all decided by GET /campaigns/available-slots, never
 * here. Also finds the rep's single mailbox when the campaign has none chosen yet.
 */
import { useEffect, useState } from "react";

import {
  getAvailableSlotsCampaignsAvailableSlotsGet,
  listOwnMailboxesSendingOwnMailboxesGet,
  type AvailableSlotsResponse,
} from "@/lib/outbox/api";

export type StartSlotsState = Readonly<{
  answer: AvailableSlotsResponse | null;
  loading: boolean;
  /** A plain sentence when the slots could not be loaded or no mailbox can be chosen. */
  problem: string | null;
}>;

const NO_MAILBOX = "Choose the sending mailbox for this campaign before picking a start time.";
const LOAD_FAILED = "The start times could not be loaded. You can still start now.";

/** The slots for `date` (YYYY-MM-DD), refreshed whenever the inputs change. */
export function useStartSlots({
  mailboxId,
  eligibleCount,
  date,
  campaignId,
}: Readonly<{
  mailboxId: string | null;
  eligibleCount: number;
  date: string;
  campaignId?: string;
}>): StartSlotsState {
  const [state, setState] = useState<StartSlotsState>({
    answer: null,
    loading: true,
    problem: null,
  });

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setState((previous) => ({ ...previous, loading: true, problem: null }));
      try {
        let mailbox = mailboxId;
        if (mailbox === null) {
          // No mailbox stored on the campaign: the rep's only own mailbox is the one used.
          const own = await listOwnMailboxesSendingOwnMailboxesGet();
          const list = own.data?.items ?? [];
          mailbox = list.length === 1 ? list[0].id : null;
        }
        if (mailbox === null) {
          if (!cancelled) setState({ answer: null, loading: false, problem: NO_MAILBOX });
          return;
        }
        const result = await getAvailableSlotsCampaignsAvailableSlotsGet({
          query: {
            mailbox_id: mailbox,
            eligible_count: eligibleCount,
            date,
            ...(campaignId ? { campaign_id: campaignId } : {}),
          },
        });
        if (cancelled) return;
        if (result.data) setState({ answer: result.data, loading: false, problem: null });
        else setState({ answer: null, loading: false, problem: LOAD_FAILED });
      } catch {
        if (!cancelled) setState({ answer: null, loading: false, problem: LOAD_FAILED });
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [mailboxId, eligibleCount, date, campaignId]);

  return state;
}
