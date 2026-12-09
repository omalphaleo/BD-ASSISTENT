"use client";

/**
 * The sending-limits form of the admin (task M5-A9).
 *
 * Needed so an admin can change the global limits and sending window (D-083) without touching
 * the database: the whole form is saved at once with the versions it was loaded with, a stale
 * screen is told to reload, and values the server finds contradictory (for example a contact
 * limit under the 3-email sequence) are shown as warnings that need an explicit "Save anyway".
 * The ranges and the rules live on the server; this form only collects values and shows answers.
 */
import { useState, type FormEvent } from "react";

import {
  getLimitsSendingLimitsGet,
  putLimitsSendingLimitsPut,
  type LimitsResponse,
} from "@/lib/admin/api";
import {
  describeAdminFailure,
  INT_LIMIT_FIELDS,
  LIMIT_FIELD_HINTS,
  LIMIT_FIELD_LABELS,
  parseWholeNumber,
  problemOf,
  warningLabel,
} from "@/lib/admin/sending";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import { describeCadence } from "@/lib/campaigns/cadence";

type Notice = { kind: "success" | "error"; text: string; list?: string[] } | null;
type Draft = Record<string, string>;

/** Turns a loaded response into the text values the inputs show. */
function toDraft(limits: LimitsResponse): Draft {
  const draft: Draft = {
    window_start: limits.values.window_start,
    window_end: limits.values.window_end,
    sequence_day_gaps: limits.values.sequence_day_gaps ?? "0,3,7",
  };
  for (const field of INT_LIMIT_FIELDS) draft[field] = String(limits.values[field]);
  return draft;
}

/** Loads the limits, then shows the form; a reload restarts the form from fresh values. */
export default function LimitsForm() {
  const view = useAdminLoaded(() => getLimitsSendingLimitsGet());
  if (view.loading) return <p aria-live="polite">Loading the limits…</p>;
  if (!view.data) {
    return (
      <p className="notice notice-error" role="alert">
        {view.error}
      </p>
    );
  }
  return <LimitsEditor key={view.generation} initial={view.data} onReload={view.reload} />;
}

/** The form with its conflict, version and error handling. */
function LimitsEditor({
  initial,
  onReload,
}: Readonly<{ initial: LimitsResponse; onReload: () => void }>) {
  const [limits, setLimits] = useState<LimitsResponse>(initial);
  const [draft, setDraft] = useState<Draft>(() => toDraft(initial));
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [stale, setStale] = useState(false);
  const current = limits;

  function setField(field: string, value: string) {
    setDraft((previous) => ({ ...previous, [field]: value }));
    setWarnings([]);
  }

  async function save(confirmConflicts: boolean) {
    const numbers: Record<string, number> = {};
    for (const field of INT_LIMIT_FIELDS) {
      const parsed = parseWholeNumber(draft[field] ?? "");
      if (parsed === null) {
        setNotice({ kind: "error", text: `${LIMIT_FIELD_LABELS[field]}: enter a whole number.` });
        return;
      }
      numbers[field] = parsed;
    }
    setBusy(true);
    setNotice(null);
    try {
      const result = await putLimitsSendingLimitsPut({
        body: {
          values: {
            ...(numbers as Record<(typeof INT_LIMIT_FIELDS)[number], number>),
            window_start: draft.window_start ?? "",
            window_end: draft.window_end ?? "",
            sequence_day_gaps: (draft.sequence_day_gaps ?? "").trim(),
          },
          versions: current.versions,
          confirm_conflicts: confirmConflicts,
        },
      });
      if (result.data) {
        setLimits(result.data);
        setDraft(toDraft(result.data));
        setWarnings([]);
        setNotice({ kind: "success", text: "The sending limits were saved." });
      } else {
        const problem = problemOf(result.error);
        const status = result.response?.status;
        if (status === 409 && problem.code === "limit_conflict") {
          // Not an error: the server wants an explicit yes before saving contradictory values.
          setWarnings(problem.warnings);
        } else if (status === 409 && problem.code === "version_conflict") {
          setStale(true);
          setNotice({ kind: "error", text: describeAdminFailure(status, result.error) });
        } else {
          setNotice({
            kind: "error",
            text: describeAdminFailure(status, result.error),
            list: problem.problems,
          });
        }
      }
    } catch {
      setNotice({ kind: "error", text: describeAdminFailure(undefined, undefined) });
    }
    setBusy(false);
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void save(false);
  }

  return (
    <form className="settings-form" onSubmit={onSubmit} aria-label="Sending limits">
      {notice && (
        <div
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          <p>{notice.text}</p>
          {notice.list && notice.list.length > 0 && (
            <ul>
              {notice.list.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {stale && (
        <p>
          <button className="button button-secondary" type="button" onClick={onReload}>
            Reload the current values
          </button>
        </p>
      )}

      {INT_LIMIT_FIELDS.map((field) => (
        <div className="field-with-hint" key={field}>
          <label className="field">
            <span>{LIMIT_FIELD_LABELS[field]}</span>
            <input
              type="text"
              inputMode="numeric"
              aria-describedby={`${field}-hint`}
              value={draft[field] ?? ""}
              onChange={(event) => setField(field, event.target.value)}
            />
          </label>
          <p className="field-hint" id={`${field}-hint`}>
            {LIMIT_FIELD_HINTS[field]}
          </p>
        </div>
      ))}
      <div className="field-with-hint">
        <label className="field">
          <span>Daily sending start time (HH:MM)</span>
          <input
            type="text"
            aria-describedby="window-start-hint"
            value={draft.window_start ?? ""}
            onChange={(event) => setField("window_start", event.target.value)}
          />
        </label>
        <p className="field-hint" id="window-start-hint">
          Use 24-hour format, for example 09:00. Applied in the contact&apos;s local time.
        </p>
      </div>
      <div className="field-with-hint">
        <label className="field">
          <span>Daily sending end time (HH:MM)</span>
          <input
            type="text"
            aria-describedby="window-end-hint"
            value={draft.window_end ?? ""}
            onChange={(event) => setField("window_end", event.target.value)}
          />
        </label>
        <p className="field-hint" id="window-end-hint">
          Emails are sent only between the start and end times, Monday to Friday.
        </p>
      </div>
      <div className="field-with-hint">
        <label className="field">
          <span>Sequence Follow-Up Schedule (Days)</span>
          <input
            type="text"
            placeholder="0,3,7"
            aria-describedby="sequence-gaps-hint"
            value={draft.sequence_day_gaps ?? ""}
            onChange={(event) => setField("sequence_day_gaps", event.target.value)}
          />
        </label>
        <p className="field-hint" id="sequence-gaps-hint" aria-live="polite">
          {describeCadence(draft.sequence_day_gaps ?? "")} Each number is the wait after the
          previous step. Reps can ask for a different schedule per campaign; you approve it.
        </p>
      </div>
      <p className="field-hint">
        Contacts who opted out are never emailed, whatever is set on this page.
      </p>

      {warnings.length > 0 && (
        <div className="notice notice-warning" role="alert">
          <p>These settings do not work well together:</p>
          <ul>
            {warnings.map((code) => (
              <li key={code}>{warningLabel(code)}</li>
            ))}
          </ul>
          <div className="row-actions">
            <button
              className="button"
              type="button"
              disabled={busy}
              onClick={() => void save(true)}
            >
              Save anyway
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={busy}
              onClick={() => setWarnings([])}
            >
              Keep editing
            </button>
          </div>
        </div>
      )}

      <div className="card-footer">
        <button className="button" type="submit" disabled={busy}>
          Save limits
        </button>
      </div>
    </form>
  );
}
