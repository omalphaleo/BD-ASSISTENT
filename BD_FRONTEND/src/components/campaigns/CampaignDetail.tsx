"use client";

/**
 * The campaign detail screen: header action bar, two-column overview + estimate cards,
 * sending tables, and leads card (task M4-B2, M5-A8).
 *
 * Approval flow (T-224, T-237): approval is per lead and there is no Approval column. A lead with an
 * open request shows "Special approval needed" in the admin's Status column (the rep sees "Waiting
 * for Approval"); the admin approves or rejects it on the lead's review screen. A rep requests one
 * lead from that screen ("Special approval from admin") or every Ready lead with the button above
 * the table. Schedule Sending shows once the campaign is Approved and every active lead is.
 * Statuses come from the server's per-lead approval_state only, so both logins agree; the server
 * enforces every rule again.
 */
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import AttachmentsPanel from "@/components/campaigns/AttachmentsPanel";
import CampaignActivityTab from "@/components/campaigns/detail/CampaignActivityTab";
import AddContactsDialog from "@/components/campaigns/detail/AddContactsDialog";
import CampaignContactsTab from "@/components/campaigns/detail/CampaignContactsTab";
import CampaignEmailsTab from "@/components/campaigns/detail/CampaignEmailsTab";
import CampaignSummary from "@/components/campaigns/CampaignSummary";
import EstimateCard from "@/components/campaigns/operation/EstimateCard";
import OperationPanel from "@/components/campaigns/operation/OperationPanel";
import LaunchCard from "@/components/campaigns/operation/LaunchCard";
import NoteDialog from "@/components/monitor/NoteDialog";
import SettingsOverridePanel from "@/components/campaigns/operation/SettingsOverridePanel";
import { toneRowClass } from "@/lib/status";
import { useCurrentUser } from "@/lib/auth-context";
import {
  isLaunchBlockedByOverride,
  OVERRIDE_BLOCK_TEXT,
} from "@/lib/campaigns/setting-override";
import {
  approveAllLeadsCampaignsCampaignIdApproveAllPost,
  requestCampaignApprovalCampaignsCampaignIdRequestApprovalPost,
  retryCampaignCampaignsCampaignIdRetryPost,
  submitCampaignCampaignsCampaignIdSubmitPost,
} from "@/lib/campaigns/api";
import {
  campaignStatusBadgeClass,
  MONITOR_STATUSES,
  describeApprovalFailure,
  describeCampaignFailure,
  allActiveLeadsApproved,
  hasUnfinishedLead,
  SCHEDULE_WAIT_TEXT,
  filterLeadsBySearch,
  filterLeadsByStatus,
  LEAD_PAGE_SIZE,
  LEAD_STATUS_FILTERS,
  leadApprovalCell,
  type LeadStatusFilter,
  leadNeedsAttention,
  leadProgressTone,
  leadProgressBadgeClass,
  leadProgressLabel,
  leadProgressTitle,
  requestStatusLabel,
  statusLabel,
} from "@/lib/campaigns/campaigns";
import {
  ESTIMATE_STATUSES,
  PANEL_STATUSES,
} from "@/lib/campaigns/operation/helpers";
import { canAddContacts } from "@/lib/campaigns/can-add-contacts";
import { useCampaignOperation } from "@/lib/campaigns/operation/use-operation";
import { useCampaign } from "@/lib/campaigns/use-campaign";
import Button from "@/components/ui/Button";
import ButtonLink from "@/components/ui/ButtonLink";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";
import Skeleton from "@/components/ui/Skeleton";
import PageHeader from "@/components/ui/PageHeader";
import Tabs, { type TabItem } from "@/components/ui/Tabs";

type Notice = Readonly<{ kind: "success" | "error"; text: string }>;

/** The sections of one campaign (T-236); the chosen one is kept in the address as ?tab=. */
const DETAIL_TABS: readonly TabItem[] = [
  { id: "overview", label: "Overview" },
  { id: "contacts", label: "Contacts" },
  { id: "emails", label: "Emails" },
  { id: "activity", label: "Activity" },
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
  // Typed text of the Leads card search box (T-250); only narrows the rows shown in the table.
  const [search, setSearch] = useState("");
  // Whether the attachments panel is open; the paperclip button in the Leads card header toggles it.
  const [showAttachments, setShowAttachments] = useState(false);
  // One Add contacts dialog serves the header button and the Contacts tab button (T-203);
  // `contactsKey` makes the Contacts tab read its list again after an add.
  const [addingContacts, setAddingContacts] = useState(false);
  const [contactsKey, setContactsKey] = useState(0);
  const op = useCampaignOperation({ campaignId, onChanged: reload });
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const requestedTab = searchParams.get("tab");
  const tab = DETAIL_TABS.some((item) => item.id === requestedTab) ? requestedTab : "overview";

  /** Switches the tab by changing the address, so a refresh or a shared link opens the same tab. */
  function selectTab(id: string) {
    router.replace(id === "overview" ? pathname : `${pathname}?tab=${id}`, { scroll: false });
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

  /**
   * Rep: asks the admin to approve every Ready lead at once with the campaign-level request
   * (scope "campaign"); the server applies the same eligibility rule as the per-lead request.
   */
  async function requestApprovalForAll() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await requestCampaignApprovalCampaignsCampaignIdRequestApprovalPost({
        path: { campaign_id: campaignId },
      });
      if (result.data) {
        const sent = result.data.changed_count;
        setNotice({
          kind: "success",
          text: `Approval requested for ${sent} lead${sent === 1 ? "" : "s"}. The admin has been notified.`,
        });
        reload();
      } else {
        setNotice({
          kind: "error",
          text: describeApprovalFailure(result.response?.status, result.error),
        });
      }
    } catch {
      setNotice({ kind: "error", text: describeApprovalFailure(undefined) });
    }
    setBusy(false);
  }

  /** Admin: approves every lead waiting for approval with the existing approve-all endpoint. */
  async function approveAll() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await approveAllLeadsCampaignsCampaignIdApproveAllPost({
        path: { campaign_id: campaignId },
      });
      if (result.data) {
        const { changed_count: approved, skipped_count: skipped } = result.data;
        const skippedText = skipped > 0 ? ` ${skipped} need attention after the final check.` : "";
        setNotice({
          kind: "success",
          text: `Approved ${approved} lead${approved === 1 ? "" : "s"}.${skippedText}`,
        });
        reload();
      } else {
        setNotice({
          kind: "error",
          text: describeApprovalFailure(result.response?.status, result.error),
        });
      }
    } catch {
      setNotice({ kind: "error", text: describeApprovalFailure(undefined) });
    }
    setBusy(false);
  }

  if (loading) return <Skeleton label="Loading…" lines={6} />;
  if (!campaign) {
    return (
      <p className="notice notice-error" role="alert">
        {error ?? describeCampaignFailure(404)}
      </p>
    );
  }

  const items = leads?.items ?? [];
  // Both filters must match. Display only: approval actions below use `items`, the whole campaign.
  const visibleItems = filterLeadsBySearch(filterLeadsByStatus(items, statusFilter), search);
  const searching = search.trim() !== "";
  const filtering = searching || statusFilter !== "all";
  const total = leads?.total ?? 0;
  const unfinished = hasUnfinishedLead(items);
  const showPanel = PANEL_STATUSES.includes(campaign.status);
  const showEstimate = ESTIMATE_STATUSES.includes(campaign.status);
  const actionsBusy = busy || op.busy;
  // Pending or rejected custom settings block launching (the server enforces it too, T-358).
  const launchBlocked = isLaunchBlockedByOverride(campaign.setting_override_status);
  // Scheduling waits for every active lead to be Approved (T-371); the server also checks pauses.
  const approvalsDone = allActiveLeadsApproved(items);
  // Admin: "Approve all" shows only for a full-campaign request, not for single-lead requests.
  const fullCampaignRequested = isAdmin && (campaign.waiting_campaign_count ?? 0) > 0;
  // Rep: leads the whole-campaign request would send (the same rule as the per-lead request).
  const requestableCount = isRep
    ? items.filter((lead) => lead.sequence_id && leadApprovalCell(lead, campaign.status, role) === "request")
        .length
    : 0;
  // Rep: the whole-campaign request was sent and the admin has not decided yet.
  const campaignRequestPending = isRep && (campaign.waiting_campaign_count ?? 0) > 0;
  // The one rule for both "Add contact" buttons (owning rep, four stages, not fully approved).
  const canAdd = canAddContacts(campaign, user, approvalsDone);

  return (
    <section className="campaign-detail-page">
      <PageHeader
        title={campaign.name}
        description={
          <span className="campaign-header-meta">
            <span className="campaign-header-status">
              Status:{" "}
              <span className={campaignStatusBadgeClass(campaign.status)}>
                {statusLabel(campaign.status)}
              </span>
            </span>
            <span aria-hidden="true"> · </span>
            <span>Owner: {campaign.owner.email}</span>
          </span>
        }
        actionsClassName="campaign-header-actions"
        actions={
          <>
        {MONITOR_STATUSES.includes(campaign.status) && (
          <ButtonLink href={`/campaigns/${campaignId}/monitor`}>
            Open execution monitor
          </ButtonLink>
        )}
        {isRep && campaign.status === "draft" && (
          <Button variant="primary"
            disabled={actionsBusy || campaign.eligible_count === 0}
            onClick={() => void act(submitCampaignCampaignsCampaignIdSubmitPost, "Submitted.")}
          >
            Submit for drafting
          </Button>
        )}
        {isRep && campaign.status === "generating" && unfinished && (
          <Button
            disabled={actionsBusy}
            onClick={() =>
              void act(retryCampaignCampaignsCampaignIdRetryPost, "Drafting was queued again.")
            }
          >
            Retry drafting
          </Button>
        )}
        {fullCampaignRequested && (
          <Button variant="primary"
            disabled={actionsBusy}
            onClick={() => void approveAll()}
          >
            Approve all
          </Button>
        )}
        {(campaign.status === "awaiting_review" ||
          campaign.status === "waiting_for_approval" ||
          campaign.status === "approved") && (
          <ButtonLink variant="primary" href={`/review?campaign=${campaign.id}`}>
            Review the drafts
          </ButtonLink>
        )}
        {canAdd && (
          <Button aria-haspopup="dialog" onClick={() => setAddingContacts(true)}>
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
              <path
                d="M8 3v10M3 8h10"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
              />
            </svg>
            Add contact
          </Button>
        )}
        {/* Rep's whole-campaign request, beside "Review the drafts" (T-249). The count only decides
            whether to show it; it is never in the label. */}
        {campaignRequestPending && (
          <Button variant="primary" disabled>
            Approval requested
          </Button>
        )}
        {!campaignRequestPending && requestableCount > 0 && (
          <Button variant="primary"
            disabled={actionsBusy}
            onClick={() => void requestApprovalForAll()}
          >
            Request approval for full campaign
          </Button>
        )}
        {showPanel && isRep && campaign.status === "approved" && !op.confirming && approvalsDone && (
          <Button variant="primary"
            disabled={actionsBusy || launchBlocked}
            title={launchBlocked ? OVERRIDE_BLOCK_TEXT : undefined}
            onClick={() => op.setConfirming(true)}
          >
            Schedule Sending
          </Button>
        )}
        {showPanel && isRep && campaign.status === "running" && (
          <Button
            disabled={actionsBusy}
            onClick={() => op.setPausing(true)}
          >
            Pause
          </Button>
        )}
        {showPanel && isRep && campaign.status === "paused" && (
          <Button variant="primary"
            disabled={actionsBusy}
            onClick={() => op.setResuming(true)}
          >
            Resume
          </Button>
        )}
        {showPanel && campaign.status !== "approved" && (
          <Button
            disabled={actionsBusy}
            onClick={() => void op.download()}
          >
            Download results (CSV)
          </Button>
        )}
        <ButtonLink href="/campaigns">
          Back to campaigns
        </ButtonLink>
          </>
        }
      />

      {/* Its own full-width notice, not squeezed between the header buttons (T-372). */}
      {showPanel && isRep && campaign.status === "approved" && !approvalsDone && (
        <p className="notice notice-info" role="status">
          {SCHEDULE_WAIT_TEXT}
        </p>
      )}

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

      {showPanel && op.pausing && (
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

      {addingContacts && (
        <AddContactsDialog
          campaignId={campaignId}
          draftedRightAway={campaign.status !== "draft"}
          onClose={() => setAddingContacts(false)}
          onAdded={() => {
            reload(); // the campaign (it may now be Generating) and its counts
            setContactsKey((key) => key + 1); // the Contacts tab list
          }}
        />
      )}
      <Tabs
        label="Campaign sections"
        tabs={DETAIL_TABS}
        activeId={tab}
        onSelect={selectTab}
      />
      {tab === "contacts" && (
        <CampaignContactsTab
          campaignId={campaignId}
          canAdd={canAdd}
          onAdd={() => setAddingContacts(true)}
          refreshKey={contactsKey}
        />
      )}
      {tab === "emails" && <CampaignEmailsTab campaignId={campaignId} />}
      {tab === "activity" && <CampaignActivityTab campaignId={campaignId} />}
      {tab === "overview" && (
      <>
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
              {filtering ? `${visibleItems.length} of ${total}` : total} lead
              {total === 1 ? "" : "s"}
            </span>
            {/* Narrows the rows already loaded; typing filters at once (T-250). */}
            <div className="campaign-search">
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="11" cy="11" r="7" />
                <path d="m21 21-4.3-4.3" />
              </svg>
              <input
                type="text"
                aria-label="Search leads"
                placeholder="Search name, title or company"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
              {search !== "" && (
                <button
                  className="campaign-search-clear"
                  type="button"
                  aria-label="Clear search"
                  title="Clear search"
                  onClick={() => setSearch("")}
                >
                  ×
                </button>
              )}
            </div>
            {/* Admins and reps attach files here; others only see the list (T-218). */}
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
              aria-label="Filter leads by email sequence status"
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

        {items.length === 0 && (
          <p className="campaign-empty-note">No leads in this campaign.</p>
        )}
        {visibleItems.some(leadNeedsAttention) && (
          <p className="table-legend">
            Highlighted rows need a look: the email sequence needs attention, or a draft check warned
            or failed. The colour matches the status.
          </p>
        )}
        {items.length > 0 && (
          <div className="campaign-table-scroll">
            <table className={`data-table ${BANDED_TABLE_CLASS}`}>
              <caption className="visually-hidden">Leads of this campaign</caption>
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Title</th>
                  <th scope="col">Company</th>
                  <th scope="col">Status</th>
                  <th scope="col">Email sequence</th>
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
                      {searching
                        ? "No leads match your search"
                        : "No leads with this status on this page."}
                    </td>
                  </tr>
                )}
                {visibleItems.map((lead) => (
                  <tr
                    key={lead.person_id}
                    className={
                      leadNeedsAttention(lead)
                        ? `campaign-row-attention ${toneRowClass(leadProgressTone(lead))}`
                        : undefined
                    }
                  >
                    <td className="campaign-cell-primary">{lead.name}</td>
                    <td>{lead.title ?? "—"}</td>
                    <td>{lead.company_name ?? "—"}</td>
                    <td>
                      {/* A lead with an open request is worded by who asks and how it was requested. */}
                      {requestStatusLabel(lead, campaign.status, role) ? (
                        <span className="badge badge-warn">
                          {requestStatusLabel(lead, campaign.status, role)}
                        </span>
                      ) : (
                        <span className={leadProgressBadgeClass(lead)} title={leadProgressTitle(lead)}>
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
            <Button
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - LEAD_PAGE_SIZE))}
            >
              Previous
            </Button>
            <span>
              {offset + 1}–{Math.min(offset + LEAD_PAGE_SIZE, total)} of {total}
            </span>
            <Button
              disabled={offset + LEAD_PAGE_SIZE >= total}
              onClick={() => setOffset(offset + LEAD_PAGE_SIZE)}
            >
              Next
            </Button>
          </div>
        )}
      </section>
      </>
      )}
    </section>
  );
}
