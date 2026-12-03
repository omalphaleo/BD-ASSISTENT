"use client";

/**
 * The test-clock controls of the admin (task M5-A9).
 *
 * Displays Application time, Real time, and Shift in a 3-column stat grid inside a card,
 * Days/Hours/Minutes in a 3-column horizontal form grid, and quick-shift + Advance + Reset
 * controls aligned in the card footer.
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
    <section className="card admin-panel-card" aria-label="Test clock">
      <div className="admin-panel-head">
        <h2 className="admin-panel-title">Test clock</h2>
        <p className="admin-panel-subtitle">
          The clock only moves forward, by at most {clock.max_offset_days} days in total.
        </p>
      </div>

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

      <dl className="admin-clock-grid">
        <div className="campaign-stat-tile">
          <dt>Application time</dt>
          <dd>{formatWhen(clock.current_time)}</dd>
        </div>
        <div className="campaign-stat-tile">
          <dt>Real time</dt>
          <dd>{formatWhen(clock.real_time)}</dd>
        </div>
        <div className="campaign-stat-tile">
          <dt>Shift</dt>
          <dd>{formatClockOffset(clock.offset_seconds)}</dd>
        </div>
      </dl>

      <form className="admin-clock-form" onSubmit={advanceCustom} aria-label="Custom advance">
        <div className="admin-clock-inputs">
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
        </div>

        <div className="card-footer admin-clock-footer">
          <div className="row-actions">
            <button
              className="button button-secondary"
              type="button"
              disabled={busy || locked}
              onClick={() => void advance({ days: 1 }, "1 day")}
            >
              +1 day
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy || locked}
              onClick={() => void advance({ hours: 1 }, "1 hour")}
            >
              +1 hour
            </button>
            <button className="button" type="submit" disabled={busy || locked}>
              Advance
            </button>
          </div>

          {!confirmingReset && (
            <button
              className="button button-secondary"
              type="button"
              disabled={busy || locked || clock.offset_seconds === 0}
              onClick={() => setConfirmingReset(true)}
            >
              Reset to real time
            </button>
          )}
        </div>
      </form>

      {confirmingReset && (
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
      )}
    </section>
  );
}
