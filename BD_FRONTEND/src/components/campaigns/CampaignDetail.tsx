"use client";

/**
 * The campaign detail screen: header action bar, two-column overview + estimate cards,
 * sending tables, and leads card (task M4-B2, M5-A8).
 *
 * Approval flow (T-224, T-237): approval is per lead and there is no Approval column. A lead with an
 * open request shows "Special approval needed" in the admin's Status column (the rep sees "Waiting
 * for Approval"); the admin approves or rejects it on the lead's review screen. A rep requests one
 * lead from that screen ("Special approval from admin") or every Ready lead with the button above
 * the table. Start sending shows once the campaign is Approved. Statuses come from the server's
 * per-lead approval_state only, so both logins agree; the server enforces every rule again.
 */
import Link from "next/link";
import { useState } from "react";

import AttachmentsPanel from "@/components/campaigns/AttachmentsPanel";
import CampaignSummary from "@/components/campaigns/CampaignSummary";
import EstimateCard from "@/components/campaigns/operation/EstimateCard";
import OperationPanel from "@/components/campaigns/operation/OperationPanel";
import LaunchCard from "@/components/campaigns/operation/LaunchCard";
import SettingsOverridePanel from "@/components/campaigns/operation/SettingsOverridePanel";
import { useCurrentUser } from "@/lib/auth-context";
import {
  isLaunchBlockedByOverride,
  OVERRIDE_BLOCK_TEXT,
} from "@/lib/campaigns/setting-override";
import {
  requestApprovalCampaignsSequencesSequenceIdRequestApprovalPost,
  retryCampaignCampaignsCampaignIdRetryPost,
  submitCampaignCampaignsCampaignIdSubmitPost,
} from "@/lib/campaigns/api";
import { approveSequenceSequencesSequenceIdApprovePost } from "@/lib/review/api";
import {
  campaignStatusBadgeClass,
  describeApprovalFailure,
  describeCampaignFailure,
  hasUnfinishedLead,
  filterLeadsByStatus,
  LEAD_PAGE_SIZE,
  LEAD_STATUS_FILTERS,
  leadApprovalCell,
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
  const user = useCurrentUser();
  const role = user.role;
  const isRep = role === "rep";
  const isAdmin = role === "admin";
  const { campaign, leads, error, loading, offset, setOffset, reload } = useCampaign(campaignId);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const [statusFilter, setStatusFilter] = useState<LeadStatusFilter>("all");
  // Whether the attachments panel is open; the paperclip button in the Leads card header toggles it.
  const [showAttachments, setShowAttachments] = useState(false);
  const op = useCampaignOperation({ campaignId, onChanged: reload });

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

  /**
   * Rep: asks the admin to approve every lead on this page that can be sent (Ready, not approved,
   * not already waiting). No bulk endpoint exists, so the per-lead call runs once per eligible lead.
   */
  async function requestApprovalForAll(sequenceIds: readonly string[]) {
    setBusy(true);
    setNotice(null);
    let sent = 0;
    let lastFailure: string | null = null;
    for (const sequenceId of sequenceIds) {
      try {
        const result = await requestApprovalCampaignsSequencesSequenceIdRequestApprovalPost({
          path: { sequence_id: sequenceId },
        });
        if (result.data) sent += 1;
        else lastFailure = describeApprovalFailure(result.response?.status, result.error);
      } catch {
        lastFailure = describeApprovalFailure(undefined);
      }
    }
    if (lastFailure) {
      const text = `${sent} of ${sequenceIds.length} leads sent for approval. ${lastFailure}`;
      setNotice({ kind: "error", text });
    } else {
      setNotice({
        kind: "success",
        text: `Approval requested for ${sent} lead${sent === 1 ? "" : "s"}. The admin has been notified.`,
      });
    }
    reload();
    setBusy(false);
  }

  /**
   * Admin: approves every asking lead on this page. No bulk approve endpoint exists, so the existing
   * per-lead approve call runs once per asking lead; only asking leads are ever sent.
   */
  async function approveAll(sequenceIds: readonly string[]) {
    setBusy(true);
    setNotice(null);
    let approved = 0;
    let lastFailure: string | null = null;
    for (const sequenceId of sequenceIds) {
      try {
        const result = await approveSequenceSequencesSequenceIdApprovePost({
          path: { sequence_id: sequenceId },
        });
        if (result.data) approved += 1;
        else lastFailure = describeApprovalFailure(result.response?.status, result.error);
      } catch {
        lastFailure = describeApprovalFailure(undefined);
      }
    }
    setNotice(
      lastFailure
        ? { kind: "error", text: `${approved} of ${sequenceIds.length} leads approved. ${lastFailure}` }
        : { kind: "success", text: `Approved ${approved} lead${approved === 1 ? "" : "s"}.` },
    );
    reload();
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
  const total = leads?.total ?? 0;
  const unfinished = hasUnfinishedLead(items);
  const showPanel = PANEL_STATUSES.includes(campaign.status);
  const showEstimate = ESTIMATE_STATUSES.includes(campaign.status);
  const actionsBusy = busy || op.busy;
  // Pending or rejected custom settings block launching (the server enforces it too, T-358).
  const launchBlocked = isLaunchBlockedByOverride(campaign.setting_override_status);
  // Sequences the rep can send for approval in one action: the same rule as each row's button.
  // Admin: leads with an open request. "Whole campaign requested" = every non-excluded lead with a
  // sequence is asking and the whole list is on this page (no backend flag exists for it).
  const askingSequenceIds = isAdmin
    ? items.flatMap((lead) =>
        lead.sequence_id && leadApprovalCell(lead, campaign.status, role) === "asking"
          ? [lead.sequence_id]
          : [],
      )
    : [];
  const sequencedCount = items.filter(
    (lead) => lead.eligibility_result !== "excluded" && lead.sequence_id,
  ).length;
  const wholeCampaignAsking =
    askingSequenceIds.length > 0 &&
    askingSequenceIds.length === sequencedCount &&
    total <= LEAD_PAGE_SIZE;
  const showApproveAllBar = askingSequenceIds.length > 1 || wholeCampaignAsking;
  const requestableSequenceIds = isRep
    ? items.flatMap((lead) =>
        lead.sequence_id && leadApprovalCell(lead, campaign.status, role) === "request"
          ? [lead.sequence_id]
          : [],
      )
    : [];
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
            {(campaign.status === "awaiting_review" ||
              campaign.status === "waiting_for_approval" ||
              campaign.status === "approved") && (
              <Link className="button" href={`/review?campaign=${campaign.id}`}>
                Review the drafts
              </Link>
            )}
            {showPanel && isRep && campaign.status === "approved" && !op.confirming && (
              <button
                className="button"
                type="button"
                disabled={actionsBusy || launchBlocked}
                title={launchBlocked ? OVERRIDE_BLOCK_TEXT : undefined}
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
                onClick={() => op.setResuming(true)}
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
        <LaunchCard
          campaignId={campaignId}
          mode="start"
          mailboxId={campaign.mailbox_id}
          eligibleCount={campaign.eligible_count}
          busy={actionsBusy}
          onConfirm={(slot) => void op.start(slot)}
          onCancel={() => op.setConfirming(false)}
        />
      )}
      {showPanel && op.resuming && (
        <LaunchCard
          campaignId={campaignId}
          mode="resume"
          mailboxId={campaign.mailbox_id}
          eligibleCount={campaign.eligible_count}
          busy={actionsBusy}
          onConfirm={(slot) => void op.resume(slot)}
          onCancel={() => op.setResuming(false)}
        />
      )}

      <div className={showEstimate ? "campaign-overview-grid" : "campaign-overview-single"}>
        <CampaignSummary campaign={campaign} />
        {showEstimate && <EstimateCard campaignId={campaignId} refreshKey={op.refreshKey} />}
      </div>

      <SettingsOverridePanel
        campaignId={campaignId}
        campaignStatus={campaign.status}
        role={role}
        onChanged={reload}
      />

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
          </div>
        </div>

        {showApproveAllBar && (
          <div className="notice notice-info row-actions" role="status">
            <span>
              {wholeCampaignAsking
                ? "Approval requested for all leads"
                : `${askingSequenceIds.length} leads need approval`}
            </span>
            <button
              className="button"
              type="button"
              disabled={actionsBusy}
              onClick={() => void approveAll(askingSequenceIds)}
            >
              Approve all
            </button>
          </div>
        )}

        {requestableSequenceIds.length > 0 && (
          <div className="row-actions">
            <button
              className="button"
              type="button"
              disabled={actionsBusy}
              onClick={() => void requestApprovalForAll(requestableSequenceIds)}
            >
              Request approval for all ({requestableSequenceIds.length})
            </button>
          </div>
        )}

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
                      {/* The admin sees an open request as "Special approval needed"; the rep keeps "Waiting for Approval". */}
                      {leadApprovalCell(lead, campaign.status, role) === "asking" ? (
                        <span className="badge badge-warn">Special approval needed</span>
                      ) : (
                        <span className={leadProgressBadgeClass(lead)}>
                          {leadProgressLabel(lead)}
                        </span>
                      )}
                      {/* The admin's reason, shown to the rep until the next request (T-224). */}
                      {lead.approval_state === "changes_requested" && lead.approval_feedback && (
                        <p className="campaign-lead-feedback">{lead.approval_feedback}</p>
                      )}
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
