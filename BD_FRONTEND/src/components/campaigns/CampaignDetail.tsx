"use client";

/**
 * The campaign detail screen: header action bar, two-column overview + estimate cards,
 * sending tables, and leads card (task M4-B2, M5-A8).
 */
import Link from "next/link";
import { useState } from "react";

import AttachmentsPanel from "@/components/campaigns/AttachmentsPanel";
import CampaignSummary from "@/components/campaigns/CampaignSummary";
import EstimateCard from "@/components/campaigns/operation/EstimateCard";
import OperationPanel from "@/components/campaigns/operation/OperationPanel";
import { useCurrentUser } from "@/lib/auth-context";
import {
  approveDraftsCampaignsCampaignIdApproveDraftsPost,
  approveReadyCampaignsCampaignIdApproveReadyPost,
  retryCampaignCampaignsCampaignIdRetryPost,
  submitCampaignCampaignsCampaignIdSubmitPost,
} from "@/lib/campaigns/api";
import {
  campaignStatusBadgeClass,
  describeApproveReady,
  describeCampaignFailure,
  hasUnfinishedLead,
  filterLeadsByStatus,
  LEAD_PAGE_SIZE,
  LEAD_STATUS_FILTERS,
  selectableReadyIds,
  type LeadStatusFilter,
  leadNeedsAttention,
  leadProgressBadgeClass,
  leadProgressLabel,
  statusLabel,
} from "@/lib/campaigns/campaigns";
import {
  ESTIMATE_STATUSES,
  PANEL_STATUSES,
} from "@/lib/campaigns/operation/helpers";
import { useCampaignOperation } from "@/lib/campaigns/operation/use-operation";
import { useCampaign } from "@/lib/campaigns/use-campaign";

type Notice = Readonly<{ kind: "success" | "error"; text: string }>;

/** Campaign states that have a live execution monitor page. */
const MONITOR_STATUSES: readonly string[] = [
  "running",
  "paused",
  "pending_admin_approval",
  "completed",
];

/** Renders the campaign for the id given, with header actions, 2-col overview and table cards. */
export default function CampaignDetail({ campaignId }: Readonly<{ campaignId: string }>) {
  const role = useCurrentUser().role;
  const isRep = role === "rep";
  const isAdmin = role === "admin";
  const { campaign, leads, error, loading, offset, setOffset, reload } = useCampaign(campaignId);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const [statusFilter, setStatusFilter] = useState<LeadStatusFilter>("all");
  const [showAttachments, setShowAttachments] = useState(false);
  const op = useCampaignOperation({ campaignId, onChanged: reload });

  /**
   * "Approve all": an admin signs off the drafts, a rep approves every Ready lead. The server
   * decides what is approved (a lead with warnings stays Ready for one-by-one review, D-091).
   */
  async function approveAllReady() {
    setBusy(true);
    setNotice(null);
    try {
      const path = { campaign_id: campaignId };
      const result = isAdmin
        ? await approveDraftsCampaignsCampaignIdApproveDraftsPost({ path })
        : await approveReadyCampaignsCampaignIdApproveReadyPost({ path });
      if (result.data) {
        setNotice({
          kind: "success",
          text:
            "approved_count" in result.data
              ? describeApproveReady(result.data)
              : "Drafts approved. The rep can now approve the campaign.",
        });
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
  const visibleItems = filterLeadsByStatus(items, statusFilter);
  // "Approve all" covers every Ready lead of the campaign, whatever the filter shows.
  const readyCount = selectableReadyIds(items).length;
  const total = leads?.total ?? 0;
  const unfinished = hasUnfinishedLead(items);
  const showPanel = PANEL_STATUSES.includes(campaign.status);
  const showEstimate = ESTIMATE_STATUSES.includes(campaign.status);
  const actionsBusy = busy || op.busy;

  return (
    <section className="campaign-detail-page">
      <header className="card campaign-header-card">
        <div className="campaign-header-row">
          <div className="campaign-header-info">
            <h1 className="campaign-header-title">{campaign.name}</h1>
            <p className="campaign-header-meta">
              <span className="campaign-header-status">
                Status:{" "}
                <span className={campaignStatusBadgeClass(campaign.status)}>
                  {statusLabel(campaign.status)}
                </span>
              </span>
              <span aria-hidden="true">·</span>
              <span>Owner: {campaign.owner.email}</span>
            </p>
          </div>

          <div className="row-actions campaign-header-actions">
            {MONITOR_STATUSES.includes(campaign.status) && (
              <Link className="button button-secondary" href={`/campaigns/${campaignId}/monitor`}>
                Open execution monitor
              </Link>
            )}
            {isRep && campaign.status === "draft" && (
              <button
                className="button"
                type="button"
                disabled={actionsBusy || campaign.eligible_count === 0}
                onClick={() => void act(submitCampaignCampaignsCampaignIdSubmitPost, "Submitted.")}
              >
                Submit for drafting
              </button>
            )}
            {isRep && campaign.status === "generating" && unfinished && (
              <button
                className="button button-secondary"
                type="button"
                disabled={actionsBusy}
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
            {showPanel && isRep && campaign.status === "approved" && !op.confirming && (
              <button
                className="button"
                type="button"
                disabled={actionsBusy}
                onClick={() => op.setConfirming(true)}
              >
                Start sending
              </button>
            )}
            {showPanel && isRep && campaign.status === "running" && (
              <button
                className="button button-secondary"
                type="button"
                disabled={actionsBusy}
                onClick={() => void op.pause()}
              >
                Pause
              </button>
            )}
            {showPanel && isRep && campaign.status === "paused" && (
              <button
                className="button"
                type="button"
                disabled={actionsBusy}
                onClick={() => void op.resume()}
              >
                Resume
              </button>
            )}
            {showPanel && campaign.status !== "approved" && (
              <button
                className="button button-secondary"
                type="button"
                disabled={actionsBusy}
                onClick={() => void op.download()}
              >
                Download results (CSV)
              </button>
            )}
            <Link className="button button-secondary" href="/campaigns">
              Back to campaigns
            </Link>
          </div>
        </div>
      </header>

      {campaign.status === "generating" && (
        <p className="notice notice-info" role="status">
          The emails are being written. This page refreshes by itself.
        </p>
      )}
      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}
      {op.notice && (
        <p
          className={`notice notice-${op.notice.kind}`}
          role={op.notice.kind === "error" ? "alert" : "status"}
        >
          {op.notice.text}
        </p>
      )}
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}

      {showPanel && op.confirming && (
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
          <div className="row-actions">
            <button
              className="button"
              type="button"
              disabled={actionsBusy}
              onClick={() => void op.start()}
            >
              Yes, start sending
            </button>
            <button
              className="button button-secondary"
              type="button"
              onClick={() => op.setConfirming(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      <div className={showEstimate ? "campaign-overview-grid" : "campaign-overview-single"}>
        <CampaignSummary campaign={campaign} />
        {showEstimate && <EstimateCard campaignId={campaignId} refreshKey={op.refreshKey} />}
      </div>

      <OperationPanel
        campaignId={campaignId}
        status={campaign.status}
        onChanged={reload}
        externalRefreshKey={op.refreshKey}
        hideHeaderActions
        hideEstimate
      />

      {showAttachments && (
        <AttachmentsPanel
          campaignId={campaignId}
          canEdit={isRep || isAdmin}
          onChanged={reload}
        />
      )}

      <section className="card campaign-table-card" aria-label="Leads">
        <div className="campaign-card-head">
          <h2 className="campaign-card-title">Leads</h2>
          <div className="campaign-card-head-actions">
            <span className="campaign-card-meta">
              {total} lead{total === 1 ? "" : "s"}
            </span>
            {/* Admins and reps attach files here; managers only see the list (T-218). */}
            <button
              className="icon-button"
              type="button"
              aria-label="Attachments"
              aria-expanded={showAttachments}
              title="Attachments"
              onClick={() => setShowAttachments((open) => !open)}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M21.4 11.1 12.2 20.3a5.5 5.5 0 0 1-7.8-7.8l9.2-9.2a3.7 3.7 0 0 1 5.2 5.2l-9.2 9.2a1.8 1.8 0 0 1-2.6-2.6l8.5-8.5" />
              </svg>
            </button>
            <select
              className="campaign-status-filter"
              aria-label="Filter leads by sequence status"
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as LeadStatusFilter)}
            >
              {LEAD_STATUS_FILTERS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            {/* The rep approves every Ready lead at once, after the admin signed off the drafts.
                Leads that need attention are opened one by one with their Open link. */}
            {isRep && campaign.status === "awaiting_review" && (
              <button
                className="button campaign-approve-button"
                type="button"
                disabled={actionsBusy || readyCount === 0 || !campaign.drafts_approved}
                title={
                  campaign.drafts_approved
                    ? undefined
                    : "An admin must approve the drafts first."
                }
                onClick={() => void approveAllReady()}
              >
                Approve all
              </button>
            )}
            {isAdmin && campaign.status === "awaiting_review" && (
              <button
                className="button"
                type="button"
                disabled={actionsBusy || campaign.drafts_approved}
                onClick={() => void approveAllReady()}
              >
                {campaign.drafts_approved ? "Drafts approved" : "Approve all"}
              </button>
            )}
          </div>
        </div>

        {items.length === 0 && (
          <p className="campaign-empty-note">No leads in this campaign.</p>
        )}
        {items.length > 0 && (
          <div className="campaign-table-scroll">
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
                {/* Keep the table and its headers when the filter matches nothing. */}
                {visibleItems.length === 0 && (
                  <tr>
                    <td
                      className="campaign-empty-note campaign-empty-cell"
                      colSpan={5}
                    >
                      No leads with this status on this page.
                    </td>
                  </tr>
                )}
                {visibleItems.map((lead) => (
                  <tr
                    key={lead.person_id}
                    className={leadNeedsAttention(lead) ? "campaign-row-attention" : undefined}
                  >
                    <td className="campaign-cell-primary">{lead.name}</td>
                    <td>{lead.title ?? "—"}</td>
                    <td>{lead.company_name ?? "—"}</td>
                    <td>
                      <span className={leadProgressBadgeClass(lead)}>
                        {leadProgressLabel(lead)}
                      </span>
                    </td>
                    <td>
                      {lead.sequence_id && lead.sequence_status !== "generating" ? (
                        <Link
                          className="campaign-table-link"
                          href={`/review/${lead.sequence_id}`}
                        >
                          Open
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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
    </section>
  );
}
