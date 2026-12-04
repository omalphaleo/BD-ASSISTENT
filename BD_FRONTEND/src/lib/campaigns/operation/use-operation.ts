"use client";

/**
 * Shared state and actions for campaign operation controls (start, pause, resume, CSV export).
 *
 * Used by both CampaignDetail (to place Pause/Resume/Download in the top header action bar)
 * and standalone OperationPanel renders.
 */
import { useState } from "react";

import {
  describeControlFailure,
  describeSkipped,
  saveResultsCsv,
} from "@/lib/campaigns/operation/helpers";
import {
  downloadResultsCampaignsCampaignIdResultsCsvGet,
  pauseCampaignCampaignsCampaignIdPausePost,
  resumeCampaignCampaignsCampaignIdResumePost,
  startCampaignCampaignsCampaignIdStartPost,
} from "@/lib/outbox/api";

export type OperationNotice = Readonly<{ kind: "success" | "error"; text: string }>;

type Result = Readonly<{
  data?: unknown;
  error?: unknown;
  response?: Response;
}>;

export function useCampaignOperation({
  campaignId,
  onChanged,
}: Readonly<{ campaignId: string; onChanged: () => void }>) {
  const [notice, setNotice] = useState<OperationNotice | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  async function run(call: () => Promise<Result>, success: (data: unknown) => string) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await call();
      if (result.data) {
        setNotice({ kind: "success", text: success(result.data) });
        setRefreshKey((key) => key + 1);
        onChanged();
      } else {
        setNotice({
          kind: "error",
          text: describeControlFailure(result.response?.status, result.error),
        });
      }
    } catch {
      setNotice({
        kind: "error",
        text: describeControlFailure(undefined, undefined),
      });
    }
    setBusy(false);
  }

  async function start() {
    setConfirming(false);
    await run(
      () => startCampaignCampaignsCampaignIdStartPost({ path: { campaign_id: campaignId } }),
      (data) => {
        const result = data as {
          planned_leads: number;
          created_messages: number;
          skipped: Record<string, number>;
        };
        // One first email per planned lead; every other queued email is a follow-up.
        const followUps = Math.max(0, result.created_messages - result.planned_leads);
        return `Sending started: ${result.planned_leads} leads sending, ${followUps} follow-ups planned. ${describeSkipped(result.skipped)}`.trim();
      },
    );
  }

  async function pause() {
    await run(
      () => pauseCampaignCampaignsCampaignIdPausePost({ path: { campaign_id: campaignId } }),
      (data) =>
        `Paused: ${(data as { held_messages: number }).held_messages} emails are on hold.`,
    );
  }

  async function resume() {
    await run(
      () => resumeCampaignCampaignsCampaignIdResumePost({ path: { campaign_id: campaignId } }),
      (data) =>
        `Resumed: ${(data as { resumed_messages: number }).resumed_messages} emails are planned again from now.`,
    );
  }

  async function download() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await downloadResultsCampaignsCampaignIdResultsCsvGet({
        path: { campaign_id: campaignId },
        parseAs: "blob",
      });
      const failure = saveResultsCsv(result);
      if (failure) setNotice({ kind: "error", text: failure });
    } catch {
      setNotice({
        kind: "error",
        text: describeControlFailure(undefined, undefined),
      });
    }
    setBusy(false);
  }

  return {
    notice,
    busy,
    confirming,
    refreshKey,
    setConfirming,
    start,
    pause,
    resume,
    download,
  };
}
