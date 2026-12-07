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
  approveChangesCampaignsCampaignIdApproveChangesPost,
  getActivityCampaignsCampaignIdActivityGet,
  getMonitorCampaignsCampaignIdMonitorGet,
  getQueueCampaignsCampaignIdQueueGet,
  pauseCampaignCampaignsCampaignIdPausePost,
  resumeCampaignCampaignsCampaignIdResumePost,
  type ActivityResponse,
  type MonitorResponse,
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
  const [activity, setActivity] = useState<ActivityResponse | null>(null);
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

  const load = useCallback(async () => {
    const mine = ++requestId.current;
    try {
      const path = { campaign_id: campaignId };
      const [monitorResult, queueResult, activityResult] = await Promise.all([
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
    } catch {
      if (mine === requestId.current)
        setError(describeMonitorFailure(undefined, undefined));
    }
    if (mine === requestId.current) setLoading(false);
  }, [campaignId, filter, page]);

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
    async (call: () => Promise<Result>, success: string) => {
      setBusy(true);
      setNotice(null);
      try {
        const result = await call();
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
    },
    [load],
  );

  const path = { campaign_id: campaignId };
  return {
    monitor,
    queue,
    activity,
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
    pause: () =>
      act(
        () => pauseCampaignCampaignsCampaignIdPausePost({ path }),
        "Campaign paused. The remaining emails are on hold.",
      ),
    resume: () =>
      act(
        () => resumeCampaignCampaignsCampaignIdResumePost({ path }),
        "Campaign resumed. Only unsent emails will go out.",
      ),
    approve: () =>
      act(
        () => approveChangesCampaignsCampaignIdApproveChangesPost({ path }),
        "Changes approved. The campaign can be resumed.",
      ),
  };
}
