"use client";

/**
 * Control bar of the campaign execution monitor.
 *
 * Needed so a rep sees at a glance what the campaign is doing (status badge, live countdown to
 * the next send) and can act at once: Pause (one click), Edit Unsent Emails, Approve Changes
 * (admin) and Resume. Which buttons are enabled comes from the server (`actions`); this component
 * holds no role or state rule, it only disables a button the server did not allow.
 */
import { useEffect, useState } from "react";

import type { MonitorResponse } from "@/lib/monitor/api";
import {
  countdownText,
  monitorStatusClass,
  monitorStatusLabel,
  secondsUntilNext,
} from "@/lib/monitor/monitor";

type Props = Readonly<{
  monitor: MonitorResponse;
  receivedAtMs: number;
  busy: boolean;
  editing: boolean;
  onPause: () => void;
  onResume: () => void;
  onApprove: () => void;
  onToggleEdit: () => void;
}>;

export default function MonitorHeader({
  monitor,
  receivedAtMs,
  busy,
  editing,
  onPause,
  onResume,
  onApprove,
  onToggleEdit,
}: Props) {
  // Ticks once a second so the countdown moves between server refreshes.
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const seconds = secondsUntilNext(
    monitor.next_send_at,
    monitor.server_now,
    receivedAtMs,
    nowMs,
  );
  const { actions, status } = monitor;

  return (
    <header className={`card monitor-header ${monitorStatusClass(status)}`}>
      <div className="monitor-header-info">
        <h1 className="monitor-title">{monitor.name}</h1>
        <p className="monitor-status-line">
          <span
            className={`monitor-status ${monitorStatusClass(status)}`}
            role="status"
          >
            {monitorStatusLabel(status)}
          </span>
          <span className="monitor-countdown" aria-live="off">
            {countdownText(status, seconds, monitor.warming_up)}
          </span>
        </p>
        <p className="monitor-gap-note">
          Emails go out{" "}
          {monitor.send_gap_min_seconds === monitor.send_gap_max_seconds
            ? monitor.send_gap_min_seconds
            : `${monitor.send_gap_min_seconds}–${monitor.send_gap_max_seconds}`}{" "}
          seconds apart, so a defect can be caught before the rest of the batch
          is sent.
        </p>
      </div>

      <div className="monitor-actions">
        {/* Pause is the prominent, single-click control: always rendered, enabled while running. */}
        <button
          className="button monitor-pause"
          type="button"
          disabled={busy || !actions.can_pause}
          onClick={onPause}
        >
          Pause Campaign
        </button>
        <button
          className="button button-secondary"
          type="button"
          aria-pressed={editing}
          disabled={busy || !actions.can_edit}
          onClick={onToggleEdit}
        >
          Edit Unsent Emails
        </button>
        {actions.can_approve && (
          <button
            className="button monitor-approve"
            type="button"
            disabled={busy}
            onClick={onApprove}
          >
            Approve Changes
          </button>
        )}
        <button
          className="button"
          type="button"
          disabled={busy || !actions.can_resume}
          title={
            status === "pending_admin_approval"
              ? "An admin must approve the changes before resuming."
              : undefined
          }
          onClick={onResume}
        >
          Resume Campaign
        </button>
      </div>

      {status === "pending_admin_approval" && (
        <p className="monitor-banner" role="note">
          Unsent emails were edited. Resume stays disabled until an admin
          approves the changes.
        </p>
      )}
    </header>
  );
}
