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
import { useState } from "react";

import ActivityLog from "@/components/monitor/ActivityLog";
import InspectEditor from "@/components/monitor/InspectEditor";
import MonitorHeader from "@/components/monitor/MonitorHeader";
import ProgressSummary from "@/components/monitor/ProgressSummary";
import QueueTable from "@/components/monitor/QueueTable";
import { useMonitor } from "@/lib/monitor/use-monitor";
import Skeleton from "@/components/ui/Skeleton";

export default function MonitorScreen({
  campaignId,
}: Readonly<{ campaignId: string }>) {
  const state = useMonitor(campaignId);
  const [openMessageId, setOpenMessageId] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);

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
        <Link className="campaign-table-link" href={`/campaigns/${campaignId}`}>
          ← Back to campaign
        </Link>
      </p>
      <MonitorHeader
        monitor={monitor}
        receivedAtMs={state.receivedAtMs}
        busy={state.busy}
        editing={editing}
        onPause={() => void state.pause()}
        onResume={() => void state.resume()}
        onApprove={() => void state.approve()}
        onToggleEdit={() => setEditing((value) => !value)}
      />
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
      <ProgressSummary counts={monitor.counts} />
      {openMessageId && (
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
            state.setNotice({
              kind: "success",
              text: "Saved. The campaign now waits for an admin to approve the changes.",
            });
            void state.reload();
          }}
        />
      )}
      <QueueTable
        queue={state.queue}
        filter={state.filter}
        page={state.page}
        onFilter={state.changeFilter}
        onPage={state.changePage}
        onOpen={setOpenMessageId}
        serverNowMs={state.serverNowMs}
      />
      <ActivityLog activity={state.activity} />
    </section>
  );
}
