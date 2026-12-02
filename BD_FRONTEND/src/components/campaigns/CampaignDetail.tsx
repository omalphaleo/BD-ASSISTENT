"use client";

/**
 * The campaign detail screen: summary, actions and per-lead status (task M4-B2).
 *
 * Needed so a rep can follow a campaign from draft to drafted sequences, and a manager or admin
 * can read it. It shows the server's counts, one page of leads with their eligibility and
 * drafting progress, and refreshes by itself while the campaign is generating. A draft can be
 * submitted and a stuck generating campaign can be re-queued; every button is shown to every
 * signed-in user and the server allows or refuses (a refusal appears as a message). Review links
 * go to the review pages by path only (built in M4-B5). From M5-A8 it also mounts the sending
 * panel (`components/campaigns/operation`), which shows itself only for an approved, running,
 * paused or completed campaign and reloads this screen after a start, pause or resume.
 */
import { useCurrentUser } from "@/lib/auth-context";
import Link from "next/link";
import { useState } from "react";

import CampaignSummary from "@/components/campaigns/CampaignSummary";
import OperationPanel from "@/components/campaigns/operation/OperationPanel";
import {
  retryCampaignCampaignsCampaignIdRetryPost,
  submitCampaignCampaignsCampaignIdSubmitPost,
} from "@/lib/campaigns/api";
import {
  describeCampaignFailure,
  hasUnfinishedLead,
  leadProgressLabel,
  LEAD_PAGE_SIZE,
  statusLabel,
} from "@/lib/campaigns/campaigns";
import { useCampaign } from "@/lib/campaigns/use-campaign";

type Notice = Readonly<{ kind: "success" | "error"; text: string }>;

/** Renders the campaign for the id given, with Submit or Retry when they apply. */
export default function CampaignDetail({ campaignId }: Readonly<{ campaignId: string }>) {
  // Only the owning rep submits or retries (the server enforces it); others read.
  const isRep = useCurrentUser().role === "rep";
  const { campaign, leads, error, loading, offset, setOffset, reload } = useCampaign(campaignId);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);

  async function act(
    call: typeof submitCampaignCampaignsCampaignIdSubmitPost,
    success: string,
  ) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await call({ path: { campaign_id: campaignId } });
      if (result.data) {
        setNotice({ kind: "success", text: success });
        reload();
      } else {
        setNotice({
          kind: "error",
          text: describeCampaignFailure(result.response?.status, result.error),
        });
      }
    } catch {
      setNotice({ kind: "error", text: describeCampaignFailure(undefined) });
    }
    setBusy(false);
  }

  if (loading) return <p aria-live="polite">Loading…</p>;
  if (!campaign) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? describeCampaignFailure(404)}
      </p>
    );
  }

  const items = leads?.items ?? [];
  const total = leads?.total ?? 0;
  const unfinished = hasUnfinishedLead(items);
  return (
    <section>
      <h1>{campaign.name}</h1>
      <p>
        Status: <span className="badge">{statusLabel(campaign.status)}</span> · Owner:{" "}
        {campaign.owner.email}
      </p>
      {campaign.status === "generating" && (
        <p className="notice notice-info" role="status">
          The emails are being written. This page refreshes by itself.
        </p>
      )}
      <CampaignSummary campaign={campaign} />

      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}

      <div className="row-actions">
        {isRep && campaign.status === "draft" && (
          <button
            className="button"
            type="button"
            disabled={busy || campaign.eligible_count === 0}
            onClick={() => void act(submitCampaignCampaignsCampaignIdSubmitPost, "Submitted.")}
          >
            Submit for drafting
          </button>
        )}
        {isRep && campaign.status === "generating" && unfinished && (
          <button
            className="button button-secondary"
            type="button"
            disabled={busy}
            onClick={() =>
              void act(retryCampaignCampaignsCampaignIdRetryPost, "Drafting was queued again.")
            }
          >
            Retry drafting
          </button>
        )}
        {(campaign.status === "awaiting_review" || campaign.status === "approved") && (
          <Link className="button" href={`/review?campaign=${campaign.id}`}>
            Review the drafts
          </Link>
        )}
        <Link className="button button-secondary" href="/campaigns">
          Back to campaigns
        </Link>
      </div>

      <OperationPanel campaignId={campaignId} status={campaign.status} onChanged={reload} />

      <h2>Leads</h2>
      {items.length === 0 && <p>No leads in this campaign.</p>}
      {items.length > 0 && (
        <table className="data-table">
          <caption className="visually-hidden">Leads of this campaign</caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Title</th>
              <th scope="col">Company</th>
              <th scope="col">Status</th>
              <th scope="col">Sequence</th>
            </tr>
          </thead>
          <tbody>
            {items.map((lead) => (
              <tr key={lead.person_id}>
                <td>{lead.name}</td>
                <td>{lead.title ?? "—"}</td>
                <td>{lead.company_name ?? "—"}</td>
                <td>{leadProgressLabel(lead)}</td>
                <td>
                  {lead.sequence_id && lead.sequence_status !== "generating" ? (
                    <Link href={`/review/${lead.sequence_id}`}>Open</Link>
                  ) : (
                    "—"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {total > LEAD_PAGE_SIZE && (
        <div className="pager">
          <button
            className="button button-secondary"
            type="button"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - LEAD_PAGE_SIZE))}
          >
            Previous
          </button>
          <span>
            {offset + 1}–{Math.min(offset + LEAD_PAGE_SIZE, total)} of {total}
          </span>
          <button
            className="button button-secondary"
            type="button"
            disabled={offset + LEAD_PAGE_SIZE >= total}
            onClick={() => setOffset(offset + LEAD_PAGE_SIZE)}
          >
            Next
          </button>
        </div>
      )}
    </section>
  );
}
