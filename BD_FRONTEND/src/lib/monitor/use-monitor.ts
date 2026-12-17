"use client";

/**
 * State, live polling and actions of the campaign execution monitor.
 *
 * Needed so the screen components stay presentational: this hook loads the header, the job queue
 * tab and the activity log together, refreshes them every few seconds while the tab is visible,
 * and wraps Pause, Resume and Approve so each reloads the data and reports a plain notice. The
 * server decides what each button may do; a refused action just shows the server's fixed reason.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import {
  adminFinalizeChangesCampaignsCampaignIdPauseReviewAdminFinalizePost,
  approveChangeCampaignsCampaignIdPauseReviewChangesChangeIdApprovePost,
  approveChangesCampaignsCampaignIdApproveChangesPost,
  rejectChangeCampaignsCampaignIdPauseReviewChangesChangeIdRejectPost,
  getActivityCampaignsCampaignIdActivityGet,
  getMonitorCampaignsCampaignIdMonitorGet,
  getPauseReviewCampaignsCampaignIdPauseReviewGet,
  getQueueCampaignsCampaignIdQueueGet,
  pauseCampaignCampaignsCampaignIdPausePost,
  rejectChangesCampaignsCampaignIdRejectChangesPost,
  resumeCampaignCampaignsCampaignIdResumePost,
  submitChangesCampaignsCampaignIdPauseReviewSubmitPost,
  type CampaignTimelineResponse,
  type MonitorResponse,
  type PauseReviewResponse,
  type QueueFilter,
  type QueueResponse,
} from "@/lib/monitor/api";
import {
  describeMonitorFailure,
  IDLE_POLL_MS,
  QUEUE_PAGE_SIZE,
  RUNNING_POLL_MS,
  SENDING_POLL_MS,
  hasSendingRows,
} from "@/lib/monitor/monitor";

export type MonitorNotice = Readonly<{
  kind: "success" | "error";
  text: string;
}>;

type Result = Readonly<{
  data?: unknown;
  error?: unknown;
  response?: Response;
}>;

export function useMonitor(campaignId: string) {
  const [monitor, setMonitor] = useState<MonitorResponse | null>(null);
  const [queue, setQueue] = useState<QueueResponse | null>(null);
  const [activity, setActivity] = useState<CampaignTimelineResponse | null>(null);
  const [review, setReview] = useState<PauseReviewResponse | null>(null);
  // The review's "show unchanged emails" toggle; it changes what the server returns.
  const [showUnchanged, setShowUnchanged] = useState(false);
  const [filter, setFilter] = useState<QueueFilter>("all");
  const [page, setPage] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<MonitorNotice | null>(null);
  const [busy, setBusy] = useState(false);
  // When the monitor answer arrived: with the server's clock it fixes the countdown.
  const [receivedAtMs, setReceivedAtMs] = useState(() => Date.now());
  const [loading, setLoading] = useState(true);
  // Browser time, refreshed every second so "scheduled" rows flip to "sending" when due.
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  // The latest request wins: a slow older answer must not overwrite a newer one.
  const requestId = useRef(0);
  // The newest review the server sent; actions return it so the screen can react to the result.
  const latestReview = useRef<PauseReviewResponse | null>(null);

  const load = useCallback(async () => {
    const mine = ++requestId.current;
    try {
      const path = { campaign_id: campaignId };
      const [monitorResult, queueResult, activityResult, reviewResult] =
        await Promise.all([
          getMonitorCampaignsCampaignIdMonitorGet({ path }),
          getQueueCampaignsCampaignIdQueueGet({
            path,
            query: {
              status: filter,
              limit: QUEUE_PAGE_SIZE,
              offset: page * QUEUE_PAGE_SIZE,
            },
          }),
          getActivityCampaignsCampaignIdActivityGet({ path }),
          getPauseReviewCampaignsCampaignIdPauseReviewGet({
            path,
            query: { include_unchanged: showUnchanged },
          }),
        ]);
      if (mine !== requestId.current) return;
      if (!monitorResult.data) {
        setError(
          describeMonitorFailure(
            monitorResult.response?.status,
            monitorResult.error,
          ),
        );
      } else {
        setMonitor(monitorResult.data);
        setReceivedAtMs(Date.now());
        setError(null);
      }
      if (queueResult.data) setQueue(queueResult.data);
      if (activityResult.data) setActivity(activityResult.data);
      if (reviewResult.data) {
        latestReview.current = reviewResult.data;
        setReview(reviewResult.data);
      }
    } catch {
      if (mine === requestId.current)
        setError(describeMonitorFailure(undefined, undefined));
    }
    if (mine === requestId.current) setLoading(false);
  }, [campaignId, filter, page, showUnchanged]);

  useEffect(() => {
    // Deferred one tick so the first load is not a synchronous state update inside the effect.
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  // The server's clock, moved forward by the time since the answer arrived: it decides which
  // scheduled emails are already being sent. Ticks once a second via `nowMs`.
  const serverNowMs = monitor
    ? Date.parse(monitor.server_now) + (nowMs - receivedAtMs)
    : 0;
  const sending = hasSendingRows(queue?.items ?? [], serverNowMs);
  let interval = IDLE_POLL_MS;
  if (monitor?.status === "running")
    interval = sending ? SENDING_POLL_MS : RUNNING_POLL_MS;
  useEffect(() => {
    // Polling stops while the browser tab is hidden and reloads once when it is shown again.
    let timer: ReturnType<typeof setInterval> | null = null;
    const stop = () => {
      if (timer !== null) clearInterval(timer);
      timer = null;
    };
    const start = () => {
      timer ??= setInterval(() => void load(), interval);
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void load();
        start();
      } else {
        stop();
      }
    };
    if (document.visibilityState === "visible") start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [load, interval]);

  const act = useCallback(
    async (
      call: () => Promise<Result>,
      success: string,
    ): Promise<PauseReviewResponse | null> => {
      setBusy(true);
      setNotice(null);
      let succeeded = false;
      try {
        const result = await call();
        succeeded = Boolean(result.data);
        setNotice(
          result.data
            ? { kind: "success", text: success }
            : {
                kind: "error",
                text: describeMonitorFailure(
                  result.response?.status,
                  result.error,
                ),
              },
        );
      } catch {
        setNotice({
          kind: "error",
          text: describeMonitorFailure(undefined, undefined),
        });
      }
      await load();
      setBusy(false);
      // The refreshed review after a successful action; null when the action failed.
      return succeeded ? latestReview.current : null;
    },
    [load],
  );

  const path = { campaign_id: campaignId };
  return {
    monitor,
    queue,
    activity,
    review,
    showUnchanged,
    setShowUnchanged,
    filter,
    page,
    error,
    notice,
    busy,
    loading,
    receivedAtMs,
    serverNowMs,
    reload: load,
    setNotice,
    changeFilter: (next: QueueFilter) => {
      setFilter(next);
      setPage(0);
    },
    changePage: setPage,
    pause: (pauseReason: string) =>
      act(
        () =>
          pauseCampaignCampaignsCampaignIdPausePost({
            path,
            body: { pause_reason: pauseReason },
          }),
        "Campaign paused. The remaining emails are on hold.",
      ),
    submitChanges: (overallChangeNote: string) =>
      act(
        () =>
          submitChangesCampaignsCampaignIdPauseReviewSubmitPost({
            path,
            body: { overall_change_note: overallChangeNote },
          }),
        "Changes sent to an admin for approval.",
      ),
    reject: (adminFeedback: string) =>
      act(
        () =>
          rejectChangesCampaignsCampaignIdRejectChangesPost({
            path,
            body: { admin_feedback: adminFeedback },
          }),
        "Changes sent back to the rep. The campaign stays paused.",
      ),
    approveItem: (changeId: string) =>
      act(
        () =>
          approveChangeCampaignsCampaignIdPauseReviewChangesChangeIdApprovePost(
            {
              path: { ...path, change_id: changeId },
            },
          ),
        "Change approved.",
      ),
    rejectItem: (changeId: string, adminFeedback: string) =>
      act(
        () =>
          rejectChangeCampaignsCampaignIdPauseReviewChangesChangeIdRejectPost({
            path: { ...path, change_id: changeId },
            body: { admin_feedback: adminFeedback },
          }),
        "Change sent back to the rep.",
      ),
    resume: () =>
      act(
        () => resumeCampaignCampaignsCampaignIdResumePost({ path }),
        "Campaign resumed. Only unsent emails will go out.",
      ),
    finalize: (overallChangeNote: string) =>
      act(
        () =>
          adminFinalizeChangesCampaignsCampaignIdPauseReviewAdminFinalizePost({
            path,
            body: { overall_change_note: overallChangeNote || null },
          }),
        "Changes approved and finalized. You can resume the campaign.",
      ),
    approve: () =>
      act(
        () => approveChangesCampaignsCampaignIdApproveChangesPost({ path }),
        "Changes approved. The campaign stays paused until the owner resumes it.",
      ),
  };
}
