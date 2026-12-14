"use client";

/**
 * The sending part of the campaign detail screen (task M5-A8).
 *
 * Supports standalone rendering (with its own Sending heading, action buttons, and EstimateCard)
 * as well as coordinated rendering inside CampaignDetail (where action buttons live in the top
 * page header and EstimateCard sits beside Campaign Details in the two-column overview row).
 */
import EstimateCard from "@/components/campaigns/operation/EstimateCard";
import HistoryTable from "@/components/campaigns/operation/HistoryTable";
import LeadStatusTable from "@/components/campaigns/operation/LeadStatusTable";
import NoteDialog from "@/components/monitor/NoteDialog";
import { useCurrentUser } from "@/lib/auth-context";
import {
  ESTIMATE_STATUSES,
  PANEL_STATUSES,
} from "@/lib/campaigns/operation/helpers";
import { useCampaignOperation } from "@/lib/campaigns/operation/use-operation";

/** Renders the operation panel for a campaign in the given state; `onChanged` reloads the page. */
export default function OperationPanel({
  campaignId,
  status,
  onChanged,
  externalRefreshKey,
  hideHeaderActions = false,
  hideEstimate = false,
}: Readonly<{
  campaignId: string;
  status: string;
  onChanged: () => void;
  externalRefreshKey?: number;
  hideHeaderActions?: boolean;
  hideEstimate?: boolean;
}>) {
  const isRep = useCurrentUser().role === "rep";
  const op = useCampaignOperation({ campaignId, onChanged });

  if (!PANEL_STATUSES.includes(status)) return null;

  const refreshKey = externalRefreshKey ?? op.refreshKey;

  return (
    <section className="campaign-operation-stack" aria-label="Sending">
      {!hideHeaderActions && (
        <>
          <h2>Sending</h2>
          {op.notice && (
            <p
              className={`notice notice-${op.notice.kind}`}
              role={op.notice.kind === "error" ? "alert" : "status"}
            >
              {op.notice.text}
            </p>
          )}

          <div className="row-actions">
            {isRep && status === "approved" && !op.confirming && (
              <button
                className="button"
                type="button"
                disabled={op.busy}
                onClick={() => op.setConfirming(true)}
              >
                Schedule Sending
              </button>
            )}
            {isRep && status === "running" && (
              <button
                className="button button-secondary"
                type="button"
                disabled={op.busy}
                onClick={() => op.setPausing(true)}
              >
                Pause
              </button>
            )}
            {isRep && status === "paused" && (
              <button
                className="button"
                type="button"
                disabled={op.busy}
                onClick={() => void op.resume()}
              >
                Resume
              </button>
            )}
            {status !== "approved" && (
              <button
                className="button button-secondary"
                type="button"
                disabled={op.busy}
                onClick={() => void op.download()}
              >
                Download results (CSV)
              </button>
            )}
          </div>

          {op.pausing && (
            <NoteDialog
              title="Pause campaign"
              label="Why are you pausing this campaign?"
              hint="Required. Admins see this reason if the paused campaign is changed."
              confirmLabel="Pause campaign"
              busy={op.busy}
              onConfirm={(reason) => void op.pause(reason)}
              onCancel={() => op.setPausing(false)}
            />
          )}
          {op.confirming && (
            <div
              className="notice notice-info"
              role="alertdialog"
              aria-label="Confirm start"
            >
              <p>
                Schedule sending? Emails will be queued for every eligible lead with
                an approved sequence. This cannot be undone: an approved campaign
                can no longer be un-approved. In this version emails go only to
                the mock Outbox; nothing leaves the machine.
              </p>
              <button
                className="button"
                type="button"
                disabled={op.busy}
                onClick={() => void op.start()}
              >
                Yes, start sending
              </button>{" "}
              <button
                className="button button-secondary"
                type="button"
                onClick={() => op.setConfirming(false)}
              >
                Cancel
              </button>
            </div>
          )}
        </>
      )}

      {!hideEstimate && ESTIMATE_STATUSES.includes(status) && (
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
