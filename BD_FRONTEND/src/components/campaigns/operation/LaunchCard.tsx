"use client";

/**
 * The inline "Launch campaign" / "Resume campaign" card with the 15-minute start time picker.
 *
 * Needed so a rep can begin a campaign at a slot that fits the admin's sending window, chosen
 * from a grid of time chips beside a live summary, instead of a squeezed dropdown in an alert
 * strip. It is a normal page card (never a modal). It only renders GET /campaigns/available-slots
 * (window, estimated send time, safety buffer, finish times, why a day has no slot, the next
 * sending day, whether "start now" fits): every rule lives on the server, which also re-checks
 * the chosen slot when Start or Resume is pressed.
 */
import { useState } from "react";

import { useStartSlots } from "@/lib/campaigns/operation/use-start-slots";
import type { AvailableSlotsResponse } from "@/lib/outbox/api";

/** The selection value of the "start now" chip (a slot is selected by its ISO instant). */
const NOW = "now";

/** Today's date as YYYY-MM-DD in the browser's zone (only the day the picker opens on). */
function todayText(): string {
  return new Date().toLocaleDateString("en-CA");
}

/** Today's date as YYYY-MM-DD in the sending zone (what the server calls "today"). */
function todayIn(zone: string): string {
  return new Date().toLocaleDateString("en-CA", { timeZone: zone });
}

/** "Today by 10:17" or "Mon, 15 Dec by 10:17" for an instant, in the sending zone. */
function completionText(zone: string, instant: string): string {
  const moment = new Date(instant);
  const dayOf = (value: Date) => value.toLocaleDateString("en-CA", { timeZone: zone });
  const time = moment.toLocaleTimeString("en-GB", {
    timeZone: zone,
    hour: "2-digit",
    minute: "2-digit",
  });
  if (dayOf(moment) === dayOf(new Date())) return `Today by ${time}`;
  const day = moment.toLocaleDateString("en-GB", {
    timeZone: zone,
    weekday: "short",
    day: "numeric",
    month: "short",
  });
  return `${day} by ${time}`;
}

/** The finish instant of the current selection, or null when nothing is selected. */
function finishOf(answer: AvailableSlotsResponse, selection: string | null): string | null {
  if (selection === NOW) return answer.start_now_finish_at ?? null;
  return answer.slots.find((slot) => slot.start_at === selection)?.estimated_finish_at ?? null;
}

function ScheduleSummary({
  answer,
  eligibleCount,
  selection,
}: Readonly<{
  answer: AvailableSlotsResponse | null;
  eligibleCount: number;
  selection: string | null;
}>) {
  const finish = answer && selection ? finishOf(answer, selection) : null;
  return (
    <dl className="launch-summary" aria-label="Schedule summary">
      <div>
        <dt>Active sending window</dt>
        <dd>
          {answer
            ? `${answer.window_start_local} – ${answer.window_end_local} (${answer.timezone})`
            : "—"}
        </dd>
      </div>
      <div>
        <dt>Batch size</dt>
        <dd>
          {eligibleCount} eligible {eligibleCount === 1 ? "lead" : "leads"}
        </dd>
      </div>
      <div>
        <dt>Estimated duration</dt>
        <dd>
          {answer
            ? `~${answer.estimated_send_minutes} min send + ${answer.buffer_minutes} min safety buffer`
            : "—"}
        </dd>
      </div>
      <div>
        <dt>Projected completion</dt>
        <dd>{answer && finish ? completionText(answer.timezone, finish) : "Pick a start time"}</dd>
      </div>
    </dl>
  );
}

/** Inline card for Start (`mode="start"`) or Resume (`mode="resume"`). */
export default function LaunchCard({
  campaignId,
  mode,
  mailboxId,
  eligibleCount,
  busy,
  onConfirm,
  onCancel,
}: Readonly<{
  /** The campaign being started: its approved settings override shapes the offered slots. */
  campaignId?: string;
  mode: "start" | "resume";
  mailboxId: string | null;
  /** First emails to send; the slot rules depend on it. */
  eligibleCount: number;
  busy: boolean;
  /** `null` starts right away; otherwise the chosen slot as an ISO instant. */
  onConfirm: (scheduledStartAt: string | null) => void;
  onCancel: () => void;
}>) {
  const isStart = mode === "start";
  const [date, setDate] = useState(todayText);
  const [picked, setPicked] = useState<string | null>(null);
  const loaded = useStartSlots({ mailboxId, eligibleCount, date, campaignId });
  const { loading, problem } = loaded;
  // The previous day's answer stays in the hook while the next one loads; never show it for the
  // new date, or "Start now" would flash on a future day (T-373).
  const answer = loading ? null : loaded.answer;
  // "Start now" only exists for today, in the sending zone (the server also checks this).
  const isToday = answer !== null && date === todayIn(answer.timezone);
  const showStartNow = isToday && answer.start_now_available;

  // Today: "Start now" is the default when it fits, otherwise nothing is chosen yet. A later day
  // pre-selects its first slot (09:00 when the window opens then).
  const selection =
    picked ?? (showStartNow ? NOW : !isToday && answer ? (answer.slots[0]?.start_at ?? null) : null);
  const noSlotAtAll = answer !== null && answer.slots.length === 0 && !showStartNow;

  function changeDate(next: string) {
    setDate(next);
    setPicked(null); // a slot belongs to its own day
  }

  // A failed load still lets the rep start now: the server enforces every rule anyway.
  const canConfirm = !busy && !loading && (problem !== null || selection !== null);

  return (
    <section className="card launch-card" aria-label={isStart ? "Launch campaign" : "Resume campaign"}>
      <h2 className="launch-title">{isStart ? "Launch campaign" : "Resume campaign"}</h2>
      <div className="launch-grid">
        <div className="launch-schedule">
          <div className="launch-date-row">
            <label className="field launch-date-field">
              <span>Start date</span>
              <input type="date" value={date} onChange={(e) => changeDate(e.target.value)} />
            </label>
            <div className="launch-pills" role="group" aria-label="Quick day">
              <button
                type="button"
                className="launch-pill"
                aria-pressed={date === todayText()}
                onClick={() => changeDate(todayText())}
              >
                Today
              </button>
              <button
                type="button"
                className="launch-pill"
                aria-pressed={false}
                disabled={answer === null}
                onClick={() => answer && changeDate(answer.next_available_date)}
              >
                Next business day
              </button>
            </div>
          </div>

          <div className="launch-slots-block">
            <span className="launch-label" id="launch-slots-label">
              15-minute start time
            </span>
            {loading && <p role="status">Loading the available start times…</p>}
            {problem && <p role="status">{problem}</p>}
            {answer && (showStartNow || answer.slots.length > 0) && (
              <div className="launch-slots" role="radiogroup" aria-labelledby="launch-slots-label">
                {showStartNow && (
                  <button
                    type="button"
                    role="radio"
                    aria-checked={selection === NOW}
                    className="slot-chip slot-chip-now"
                    onClick={() => setPicked(NOW)}
                  >
                    {isStart ? "Start now" : "Resume now"}
                  </button>
                )}
                {answer.slots.map((slot) => (
                  <button
                    key={slot.start_at}
                    type="button"
                    role="radio"
                    aria-checked={selection === slot.start_at}
                    className="slot-chip"
                    onClick={() => setPicked(slot.start_at)}
                  >
                    {slot.start_local}
                  </button>
                ))}
              </div>
            )}
            {noSlotAtAll && (
              <div className="launch-empty" role="status">
                <p>{answer.unavailable_reason}</p>
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => changeDate(answer.next_available_date)}
                >
                  Switch to next available day
                </button>
              </div>
            )}
          </div>
        </div>

        <div className="launch-side">
          <ScheduleSummary answer={answer} eligibleCount={eligibleCount} selection={selection} />
          <p className="launch-note">
            {isStart
              ? "Once started, approved sequences cannot be un-approved."
              : "The held emails are planned again from the time you choose."}
          </p>
          <div className="launch-actions">
            <button className="button button-secondary" type="button" onClick={onCancel}>
              Cancel
            </button>
            <button
              className="button"
              type="button"
              disabled={!canConfirm}
              onClick={() => onConfirm(selection === null || selection === NOW ? null : selection)}
            >
              {!isStart ? "Resume Campaign" : selection === NOW ? "Start Sending Now" : "Schedule Sending"}
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
