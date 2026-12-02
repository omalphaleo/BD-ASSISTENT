"use client";

/**
 * The test-clock controls of the admin (task M5-A9).
 *
 * Needed so a demo can move time forward day by day (follow-ups on business day 3 and 7, the
 * cooling-off) without waiting: quick "+1 day" and "+1 hour" buttons, a custom advance, and a
 * confirmed Reset to real time. The clock only moves forward (0 to 365 days in total) and is
 * refused while real sending is on; then every control is disabled and the reason is shown. The
 * server enforces all of this. After each change the clock banner is told to re-read.
 */
import { useState, type FormEvent } from "react";

import {
  advanceClockTestClockAdvancePost,
  getClockTestClockGet,
  resetClockTestClockResetPost,
  type ClockAdvanceRequest,
  type ClockStateResponse,
} from "@/lib/admin/api";
import {
  CLOCK_CHANGED_EVENT,
  describeAdminFailure,
  formatClockOffset,
  parseWholeNumber,
} from "@/lib/admin/sending";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import { formatWhen } from "@/lib/outbox/outbox";

type Notice = { kind: "success" | "error"; text: string } | null;

/** Loads the clock, then shows its controls. */
export default function TestClockPanel() {
  const view = useAdminLoaded(() => getClockTestClockGet());
  if (view.loading) return <p aria-live="polite">Loading the clock…</p>;
  if (!view.data) {
    return (
      <p className="notice notice-error" role="alert">
        {view.error}
      </p>
    );
  }
  return <ClockControls key={view.generation} initial={view.data} />;
}

/** The clock state and its controls; every change answers with the new state. */
function ClockControls({ initial }: Readonly<{ initial: ClockStateResponse }>) {
  const [state, setState] = useState<ClockStateResponse>(initial);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [confirmingReset, setConfirmingReset] = useState(false);
  const [days, setDays] = useState("0");
  const [hours, setHours] = useState("0");
  const [minutes, setMinutes] = useState("0");
  const clock = state;
  const locked = !clock.changes_allowed;

  /** Runs one clock change; the answer is the new clock state. */
  async function run(
    call: () => Promise<{ data?: ClockStateResponse; error?: unknown; response?: Response }>,
    success: string,
  ) {
    setBusy(true);
    setNotice(null);
    setConfirmingReset(false);
    try {
      const result = await call();
      if (result.data) {
        setState(result.data);
        setNotice({ kind: "success", text: success });
        // Lets the banner (mounted in the shell) re-read without polling.
        window.dispatchEvent(new Event(CLOCK_CHANGED_EVENT));
      } else {
        setNotice({
          kind: "error",
          text: describeAdminFailure(result.response?.status, result.error),
        });
      }
    } catch {
      setNotice({ kind: "error", text: describeAdminFailure(undefined, undefined) });
    }
    setBusy(false);
  }

  const advance = (body: ClockAdvanceRequest, label: string) =>
    run(() => advanceClockTestClockAdvancePost({ body }), `The clock moved forward by ${label}.`);

  function advanceCustom(event: FormEvent) {
    event.preventDefault();
    const parsed = [days, hours, minutes].map(parseWholeNumber);
    if (parsed.some((value) => value === null)) {
      setNotice({ kind: "error", text: "Days, hours and minutes must be whole numbers." });
      return;
    }
    const [d, h, m] = parsed as number[];
    if (d + h + m === 0) {
      setNotice({ kind: "error", text: "Advance by a positive amount." });
      return;
    }
    void advance({ days: d, hours: h, minutes: m }, `${d} d ${h} h ${m} min`);
  }

  return (
    <section aria-label="Test clock">
      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}
      {locked && (
        <p className="notice notice-warning" role="status">
          The clock cannot change while real sending is on.
        </p>
      )}

      <dl>
        <dt>Application time</dt>
        <dd>{formatWhen(clock.current_time)}</dd>
        <dt>Real time</dt>
        <dd>{formatWhen(clock.real_time)}</dd>
        <dt>Shift</dt>
        <dd>{formatClockOffset(clock.offset_seconds)}</dd>
      </dl>
      <p className="field-hint">
        The clock only moves forward, by at most {clock.max_offset_days} days in total.
      </p>

      <div className="row-actions">
        <button
          className="button"
          type="button"
          disabled={busy || locked}
          onClick={() => void advance({ days: 1 }, "1 day")}
        >
          +1 day
        </button>
        <button
          className="button"
          type="button"
          disabled={busy || locked}
          onClick={() => void advance({ hours: 1 }, "1 hour")}
        >
          +1 hour
        </button>
      </div>

      <form className="settings-form" onSubmit={advanceCustom} aria-label="Custom advance">
        <label className="field">
          <span>Days</span>
          <input type="text" inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value)} />
        </label>
        <label className="field">
          <span>Hours</span>
          <input type="text" inputMode="numeric" value={hours} onChange={(e) => setHours(e.target.value)} />
        </label>
        <label className="field">
          <span>Minutes</span>
          <input type="text" inputMode="numeric" value={minutes} onChange={(e) => setMinutes(e.target.value)} />
        </label>
        <div className="card-footer">
          <button className="button button-secondary" type="submit" disabled={busy || locked}>
            Advance
          </button>
        </div>
      </form>

      {confirmingReset ? (
        <div className="notice notice-warning" role="alert">
          <p>Put the clock back to real time? Messages scheduled by the shifted clock keep their slots.</p>
          <div className="row-actions">
            <button
              className="button button-danger"
              type="button"
              disabled={busy}
              onClick={() => void run(() => resetClockTestClockResetPost(), "The clock is back to real time.")}
            >
              Yes, reset
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() => setConfirmingReset(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <button
          className="button button-secondary"
          type="button"
          disabled={busy || locked || clock.offset_seconds === 0}
          onClick={() => setConfirmingReset(true)}
        >
          Reset to real time
        </button>
      )}
    </section>
  );
}
