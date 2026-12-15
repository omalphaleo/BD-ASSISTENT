"use client";

/**
 * The Campaign Execution & Job Queue Monitor screen.
 *
 * Needed so a rep can watch a sending campaign live and manage the pause, edit and resume
 * workflow in one place: control bar with countdown, progress, job queue and activity log. It only
 * composes the pieces and the polling hook; every rule (who may pause, edit, approve or resume,
 * and that an edit needs admin approval) is enforced by the server.
 */
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import ActivityLog from "@/components/monitor/ActivityLog";
import InspectEditor from "@/components/monitor/InspectEditor";
import MonitorHeader from "@/components/monitor/MonitorHeader";
import NoteDialog from "@/components/monitor/NoteDialog";
import PauseReviewPanel from "@/components/monitor/PauseReviewPanel";
import PauseSummaryStrip from "@/components/monitor/PauseSummaryStrip";
import ProgressSummary from "@/components/monitor/ProgressSummary";
import QueueTable from "@/components/monitor/QueueTable";
import Toast from "@/components/monitor/Toast";
import type { PauseReviewResponse } from "@/lib/monitor/api";
import { approvedChanges, unapprovedChanges } from "@/lib/monitor/monitor";
import { useMonitor } from "@/lib/monitor/use-monitor";
import Skeleton from "@/components/ui/Skeleton";

export default function MonitorScreen({
  campaignId,
  initialMessageId,
  backToEmailsTab = false,
}: Readonly<{
  campaignId: string;
  /** An email to open in the editor on arrival (from the campaign Emails tab link). */
  initialMessageId?: string;
  /** True when the user came from the campaign Emails tab: "Back to campaign" returns there. */
  backToEmailsTab?: boolean;
}>) {
  const state = useMonitor(campaignId);
  const [openMessageId, setOpenMessageId] = useState<string | null>(initialMessageId ?? null);
  const [editing, setEditing] = useState(false);
  // The pause reason is asked for before the campaign is paused (T-253).
  const [askingPauseReason, setAskingPauseReason] = useState(false);
  // Which pause-review tab the job queue shows instead of a queue filter (T-255, T-367).
  const [reviewTab, setReviewTab] = useState<"pending" | "approved" | null>(
    null,
  );
  // Counts up each time the screen should scroll to the job queue / the open editor.
  const [queueScroll, setQueueScroll] = useState(0);
  const [editorScroll, setEditorScroll] = useState(0);
  // Each toast has its own id so showing the same text again restarts its 5-second timer.
  const [toast, setToast] = useState<{ id: number; text: string } | null>(null);
  const stripRef = useRef<HTMLDivElement>(null);
  const showToast = (text: string) => setToast({ id: Date.now(), text });
  const openEditor = (messageId: string) => {
    setOpenMessageId(messageId);
    setEditorScroll((n) => n + 1);
  };
  const queueRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<HTMLDivElement>(null);

  // Smooth-scroll after the tab has rendered. `?.` because jsdom has no scrollIntoView.
  useEffect(() => {
    if (queueScroll > 0) {
      queueRef.current?.scrollIntoView?.({
        behavior: "smooth",
        block: "start",
      });
    }
  }, [queueScroll]);
  useEffect(() => {
    if (editorScroll > 0) {
      editorRef.current?.scrollIntoView?.({
        behavior: "smooth",
        block: "start",
      });
    }
  }, [editorScroll]);

  /**
   * After an approval, once nothing is left to decide the approved items live in the
   * "Approved Changes" tab, so switch there and scroll to it (T-368).
   */
  async function afterApproval(
    action: Promise<PauseReviewResponse | null>,
  ): Promise<void> {
    const fresh = await action;
    if (
      fresh &&
      unapprovedChanges(fresh).length === 0 &&
      approvedChanges(fresh).length > 0
    ) {
      showReview("approved");
    }
  }

  /**
   * Sends the changes to an admin, then confirms with a toast and scrolls up to the status
   * banner that explains the next step (T-369).
   */
  async function submitForApproval(note: string): Promise<void> {
    const fresh = await state.submitChanges(note);
    if (!fresh) return; // the failure notice is already shown
    showToast("Changes submitted for Admin approval");
    stripRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }

  /** Opens a review tab of the job queue and scrolls the page down to it. */
  function showReview(tab: "pending" | "approved") {
    setReviewTab(tab);
    setQueueScroll((n) => n + 1);
  }

  if (state.loading) return <Skeleton label="Loading…" lines={6} />;
  if (!state.monitor) {
    return (
      <p className="notice notice-error" role="alert">
        {state.error}
      </p>
    );
  }
  const { monitor } = state;

  return (
    <section className="monitor-page">
      <p>
        <Link className="campaign-table-link" href={`/campaigns/${campaignId}${backToEmailsTab ? "?tab=emails" : ""}`}>
          ← Back to campaign
        </Link>
      </p>
      <MonitorHeader
        monitor={monitor}
        receivedAtMs={state.receivedAtMs}
        busy={state.busy}
        editing={editing}
        onPause={() => setAskingPauseReason(true)}
        onResume={() => void state.resume()}
        onToggleEdit={() => setEditing((value) => !value)}
      />
      {askingPauseReason && (
        <NoteDialog
          title="Pause campaign"
          label="Why are you pausing this campaign?"
          hint="Required. Admins see this reason if the paused campaign is changed."
          confirmLabel="Pause campaign"
          busy={state.busy}
          onConfirm={(reason) => {
            setAskingPauseReason(false);
            void state.pause(reason);
          }}
          onCancel={() => setAskingPauseReason(false)}
        />
      )}
      {state.notice && (
        <p
          className={`notice notice-${state.notice.kind}`}
          role={state.notice.kind === "error" ? "alert" : "status"}
        >
          {state.notice.text}
        </p>
      )}
      {state.error && (
        <p className="notice notice-error" role="alert">
          {state.error}
        </p>
      )}
      {editing && monitor.actions.can_edit && !openMessageId && (
        <p className="notice notice-info">
          Choose an email in the queue and press “Inspect / Edit” to correct it.
        </p>
      )}
      {state.review && (
        <div ref={stripRef}>
          <PauseSummaryStrip
            review={state.review}
            onReview={() => showReview("pending")}
            onViewApproved={() => showReview("approved")}
          />
        </div>
      )}
      <ProgressSummary counts={monitor.counts} />
      {openMessageId && (
        <div ref={editorRef}>
          <InspectEditor
            key={openMessageId}
            campaignId={campaignId}
            messageId={openMessageId}
            onClose={() => setOpenMessageId(null)}
            onRemoved={() => {
              setOpenMessageId(null);
              state.setNotice({
                kind: "success",
                text: "Lead removed from the campaign. Its unsent emails were deleted.",
              });
              void state.reload();
            }}
            onSaved={() => {
              // Confirm, close the editor and take the rep to the saved diff (T-367).
              showToast(
                state.review?.admin_flow
                  ? "Changes saved and added to Admin Changes"
                  : "Changes saved and added to Pending Approval",
              );
              setOpenMessageId(null);
              showReview("pending");
              void state.reload();
            }}
          />
        </div>
      )}
      <div ref={queueRef}>
        <QueueTable
          queue={state.queue}
          filter={state.filter}
          page={state.page}
          onFilter={(next) => {
            setReviewTab(null);
            state.changeFilter(next);
          }}
          onPage={state.changePage}
          onOpen={openEditor}
          serverNowMs={state.serverNowMs}
          reviewTabs={[
            {
              id: "review-pending",
              // An admin's own edits need no approval request, so the tab reads differently.
              label: state.review?.admin_flow
                ? "Admin Changes"
                : "Pending Approval",
              count: unapprovedChanges(state.review).length,
              active: reviewTab === "pending",
              onSelect: () => setReviewTab("pending"),
            },
            // Approved items move here so the pending tab only shows what still needs action.
            ...(approvedChanges(state.review).length > 0
              ? [
                  {
                    id: "review-approved",
                    label: "Approved Changes",
                    count: approvedChanges(state.review).length,
                    active: reviewTab === "approved",
                    onSelect: () => setReviewTab("approved"),
                  },
                ]
              : []),
          ]}
          reviewContent={
            state.review && reviewTab ? (
              <PauseReviewPanel
                review={state.review}
                view={reviewTab}
                busy={state.busy}
                canEdit={monitor.actions.can_edit}
                showUnchanged={state.showUnchanged}
                onToggleUnchanged={state.setShowUnchanged}
                onInspect={openEditor}
                onSubmit={(note) => void submitForApproval(note)}
                onApprove={() => void afterApproval(state.approve())}
                onFinalize={(note) => void afterApproval(state.finalize(note))}
                onReject={(feedback) => void state.reject(feedback)}
                onApproveItem={(id) =>
                  void afterApproval(state.approveItem(id))
                }
                onRejectItem={(id, feedback) =>
                  void state.rejectItem(id, feedback)
                }
              />
            ) : null
          }
        />
      </div>
      <ActivityLog activity={state.activity} />
      {toast && (
        <Toast
          key={toast.id}
          message={toast.text}
          onDismiss={() => setToast(null)}
        />
      )}
    </section>
  );
}
