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
  // Whether the Resume dialog (with the start time picker) is open.
  const [resuming, setResuming] = useState(false);
  // Whether the Pause dialog (mandatory reason, T-253) is open.
  const [pausing, setPausing] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  // `success` may return a whole notice when a 2xx answer still needs the error style.
  async function run(
    call: () => Promise<Result>,
    success: (data: unknown) => string | OperationNotice,
  ) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await call();
      if (result.data) {
        const outcome = success(result.data);
        setNotice(typeof outcome === "string" ? { kind: "success", text: outcome } : outcome);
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

  async function start(scheduledStartAt: string | null = null) {
    setConfirming(false);
    await run(
      () =>
        startCampaignCampaignsCampaignIdStartPost({
          path: { campaign_id: campaignId },
          // The body is sent only for a chosen slot; the server re-checks it (invalid_start_slot).
          ...(scheduledStartAt ? { body: { scheduled_start_at: scheduledStartAt } } : {}),
        }),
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

  async function pause(pauseReason: string) {
    setPausing(false);
    await run(
      () =>
        pauseCampaignCampaignsCampaignIdPausePost({
          path: { campaign_id: campaignId },
          body: { pause_reason: pauseReason },
        }),
      (data) =>
        `Paused: ${(data as { held_messages: number }).held_messages} emails are on hold.`,
    );
  }

  async function resume(scheduledStartAt: string | null = null) {
    setResuming(false);
    await run(
      () =>
        resumeCampaignCampaignsCampaignIdResumePost({
          path: { campaign_id: campaignId },
          ...(scheduledStartAt ? { body: { scheduled_start_at: scheduledStartAt } } : {}),
        }),
      (data) => {
        const result = data as {
          status: string;
          resumed_messages: number;
          reason?: string | null;
          scheduled_start_at?: string | null;
        };
        if (result.status === "paused") {
          return { kind: "error", text: `Still paused: ${result.reason}` };
        }
        const from = result.scheduled_start_at
          ? new Date(result.scheduled_start_at).toLocaleString()
          : "now";
        return `Resumed: ${result.resumed_messages} emails are planned again from ${from}.`;
      },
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
    resuming,
    pausing,
    refreshKey,
    setConfirming,
    setResuming,
    setPausing,
    start,
    pause,
    resume,
    download,
  };
}
