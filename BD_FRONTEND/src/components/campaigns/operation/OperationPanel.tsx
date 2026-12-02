"use client";

/**
 * The sending part of the campaign detail screen (task M5-A8).
 *
 * Needed so the owning rep can start, pause and resume sending and follow the campaign, while
 * managers and admins read the same information. Start asks for confirmation first (an approved
 * campaign cannot be un-approved afterwards, and in this version emails only go to the mock
 * Outbox); Pause and Resume act at once, and Resume stays an explicit click (D-015). Every button
 * is shown to reps and the server allows or refuses (a refusal appears as a plain sentence). The
 * panel holds no rule: the estimate, the status rows and the results file come from the server.
 */
import { useState } from "react";

import EstimateCard from "@/components/campaigns/operation/EstimateCard";
import HistoryTable from "@/components/campaigns/operation/HistoryTable";
import LeadStatusTable from "@/components/campaigns/operation/LeadStatusTable";
import { useCurrentUser } from "@/lib/auth-context";
import {
  describeControlFailure,
  describeSkipped,
  ESTIMATE_STATUSES,
  PANEL_STATUSES,
  saveResultsCsv,
} from "@/lib/campaigns/operation/helpers";
import {
  downloadResultsCampaignsCampaignIdResultsCsvGet,
  pauseCampaignCampaignsCampaignIdPausePost,
  resumeCampaignCampaignsCampaignIdResumePost,
  startCampaignCampaignsCampaignIdStartPost,
} from "@/lib/outbox/api";

type Notice = Readonly<{ kind: "success" | "error"; text: string }>;

type Result = Readonly<{
  data?: unknown;
  error?: unknown;
  response?: Response;
}>;

/** Renders the operation panel for a campaign in the given state; `onChanged` reloads the page. */
export default function OperationPanel({
  campaignId,
  status,
  onChanged,
}: Readonly<{ campaignId: string; status: string; onChanged: () => void }>) {
  // Only the owning rep operates a campaign (the server enforces it); others read.
  const isRep = useCurrentUser().role === "rep";
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  if (!PANEL_STATUSES.includes(status)) return null;

  async function run(
    call: () => Promise<Result>,
    success: (data: unknown) => string,
  ) {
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
      () =>
        startCampaignCampaignsCampaignIdStartPost({
          path: { campaign_id: campaignId },
        }),
      (data) => {
        const result = data as {
          planned_leads: number;
          created_messages: number;
          skipped: Record<string, number>;
        };
        return `Sending started: ${result.planned_leads} leads planned, ${result.created_messages} emails queued. ${describeSkipped(result.skipped)}`.trim();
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

  return (
    <section aria-label="Sending">
      <h2>Sending</h2>
      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}

      <div className="row-actions">
        {isRep && status === "approved" && !confirming && (
          <button
            className="button"
            type="button"
            disabled={busy}
            onClick={() => setConfirming(true)}
          >
            Start sending
          </button>
        )}
        {isRep && status === "running" && (
          <button
            className="button button-secondary"
            type="button"
            disabled={busy}
            onClick={() =>
              void run(
                () =>
                  pauseCampaignCampaignsCampaignIdPausePost({
                    path: { campaign_id: campaignId },
                  }),
                (data) =>
                  `Paused: ${(data as { held_messages: number }).held_messages} emails are on hold.`,
              )
            }
          >
            Pause
          </button>
        )}
        {isRep && status === "paused" && (
          <button
            className="button"
            type="button"
            disabled={busy}
            onClick={() =>
              void run(
                () =>
                  resumeCampaignCampaignsCampaignIdResumePost({
                    path: { campaign_id: campaignId },
                  }),
                (data) =>
                  `Resumed: ${(data as { resumed_messages: number }).resumed_messages} emails are planned again from now.`,
              )
            }
          >
            Resume
          </button>
        )}
        {status !== "approved" && (
          <button
            className="button button-secondary"
            type="button"
            disabled={busy}
            onClick={() => void download()}
          >
            Download results (CSV)
          </button>
        )}
      </div>

      {confirming && (
        <div
          className="notice notice-info"
          role="alertdialog"
          aria-label="Confirm start"
        >
          <p>
            Start sending? Emails will be queued for every eligible lead with an
            approved sequence. This cannot be undone: an approved campaign can
            no longer be un-approved. In this version emails go only to the mock
            Outbox; nothing leaves the machine.
          </p>
          <button
            className="button"
            type="button"
            disabled={busy}
            onClick={() => void start()}
          >
            Yes, start sending
          </button>{" "}
          <button
            className="button button-secondary"
            type="button"
            onClick={() => setConfirming(false)}
          >
            Cancel
          </button>
        </div>
      )}

      {ESTIMATE_STATUSES.includes(status) && (
        <EstimateCard campaignId={campaignId} refreshKey={refreshKey} />
      )}
      {status !== "approved" && (
        <>
          <LeadStatusTable campaignId={campaignId} refreshKey={refreshKey} />
          <HistoryTable campaignId={campaignId} refreshKey={refreshKey} />
        </>
      )}
    </section>
  );
}
