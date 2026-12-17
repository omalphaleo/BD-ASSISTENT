"use client";

/**
 * The sending-limits form (task M5-A9; read-only mode for reps added in T-547).
 *
 * Needed so an admin can change the global limits and sending window (D-083) without touching
 * the database: the whole form is saved at once with the versions it was loaded with, a stale
 * screen is told to reload, and values the server finds contradictory (for example a contact
 * limit under the 3-email sequence) are shown as warnings that need an explicit "Save anyway".
 * The ranges and the rules live on the server; this form only collects values and shows answers.
 */
import { useState, type FormEvent, type ReactNode } from "react";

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
import { RuleError, RuleWarning, SaveBlockedNotice } from "@/components/campaigns/RuleFeedback";
import { describeCadence } from "@/lib/campaigns/cadence";
import {
  SAVE_BLOCKED_MESSAGE,
  validateSendingRules,
  type RuleField,
} from "@/lib/campaigns/setting-rules";

type Notice = { kind: "success" | "error"; text: string; list?: string[] } | null;
type Draft = Record<string, string>;

/** The rule field each whole-number limit input is checked as (live validation, T-361). */
const RULE_FIELD_OF: Record<(typeof INT_LIMIT_FIELDS)[number], RuleField> = {
  mailbox_daily_cap: "daily",
  mailbox_hourly_cap: "hourly",
  person_contact_limit: "contacts",
  min_gap_business_days: "minGap",
  company_daily_cap: "company",
  cooling_off_days: "cooling",
};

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
export default function LimitsForm({ readOnly = false }: Readonly<{ readOnly?: boolean }>) {
  const view = useAdminLoaded(() => getLimitsSendingLimitsGet());
  if (view.loading) return <p aria-live="polite">Loading the limits…</p>;
  if (!view.data) {
    return (
      <p className="notice notice-error" role="alert">
        {view.error}
      </p>
    );
  }
  return (
    <LimitsEditor key={view.generation} initial={view.data} onReload={view.reload} readOnly={readOnly} />
  );
}

/** The unit shown at the right end of a limit input (display only; "1 day" vs "3 days"). */
function unitFor(field: (typeof INT_LIMIT_FIELDS)[number], value: string): string {
  if (field === "mailbox_daily_cap" || field === "mailbox_hourly_cap" || field === "person_contact_limit") {
    return "emails";
  }
  if (field === "company_daily_cap") return "contacts";
  return value.trim() === "1" ? "day" : "days";
}

/** One numbered card: "01. Name" as its heading, the fields in two columns inside. */
function LimitsSection({
  number,
  title,
  children,
}: Readonly<{ number: string; title: string; children: ReactNode }>) {
  return (
    <section className="admin-form admin-section" aria-label={title}>
      <h2 className="admin-section-title">
        {number}. {title}
      </h2>
      <div className="admin-form-grid">{children}</div>
    </section>
  );
}

/** The form with its conflict, version and error handling. */
function LimitsEditor({
  initial,
  onReload,
  readOnly,
}: Readonly<{ initial: LimitsResponse; onReload: () => void; readOnly: boolean }>) {
  const [limits, setLimits] = useState<LimitsResponse>(initial);
  const [draft, setDraft] = useState<Draft>(() => toDraft(initial));
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [stale, setStale] = useState(false);
  const current = limits;
  // Checked on every keystroke with the server's own ranges; any error disables Save.
  const rules = validateSendingRules(
    {
      daily: draft.mailbox_daily_cap ?? "",
      hourly: draft.mailbox_hourly_cap ?? "",
      contacts: draft.person_contact_limit ?? "",
      minGap: draft.min_gap_business_days ?? "",
      company: draft.company_daily_cap ?? "",
      cooling: draft.cooling_off_days ?? "",
      windowStart: draft.window_start ?? "",
      windowEnd: draft.window_end ?? "",
      gaps: draft.sequence_day_gaps ?? "",
    },
    current.bounds,
  );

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
    // A rep sees the form read-only; the server refuses their PUT too (T-547).
    if (readOnly || rules.hasErrors) return; // the button is disabled too; Enter must not bypass it
    void save(false);
  }

  /** One whole-number limit field with its unit, error and hint (same markup and ids as before). */
  function renderLimit(field: (typeof INT_LIMIT_FIELDS)[number]) {
    const error = rules.errors[RULE_FIELD_OF[field]];
    const value = draft[field] ?? "";
    return (
      <div className="field-with-hint" key={field}>
        <label className="field">
          <span>{LIMIT_FIELD_LABELS[field]}</span>
          {/* The unit is a display suffix only (aria-hidden); the input is unchanged. */}
          <span className="input-with-unit">
            <input
              type="text"
              inputMode="numeric"
              className={error ? "input-invalid" : undefined}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? `${field}-error ${field}-hint` : `${field}-hint`}
              value={value}
              onChange={(event) => setField(field, event.target.value)}
            />
            <span className="input-unit" aria-hidden="true">
              {unitFor(field, value)}
            </span>
          </span>
        </label>
        <RuleError id={`${field}-error`} message={error} />
        <p className="field-hint" id={`${field}-hint`}>
          {LIMIT_FIELD_HINTS[field]}
        </p>
        {field === "mailbox_hourly_cap" && (
          <>
            {rules.hourlyHint && (
              <p className="field-hint" aria-live="polite">
                {rules.hourlyHint}
              </p>
            )}
            <RuleWarning id="mailbox_hourly_cap-warning" message={rules.hourlyWarning} />
          </>
        )}
      </div>
    );
  }

  return (
    <form className="settings-form admin-sections" onSubmit={onSubmit} aria-label="Sending limits">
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

      {readOnly && (
        <p className="notice" role="note">
          These limits are read-only for your role. An admin can change them.
        </p>
      )}
      {/* T-547: a disabled fieldset turns every input read-only without touching each field. */}
      <fieldset disabled={readOnly} style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
      {/* T-247: three numbered cards; the fields, ids, hints and validation are the same as before. */}
      <LimitsSection number="01" title="Sending Limits">
        {renderLimit("mailbox_daily_cap")}
        {renderLimit("mailbox_hourly_cap")}
      </LimitsSection>
      <LimitsSection number="02" title="Contact Frequency">
        {renderLimit("person_contact_limit")}
        {renderLimit("min_gap_business_days")}
        {renderLimit("company_daily_cap")}
        {renderLimit("cooling_off_days")}
      </LimitsSection>
      <LimitsSection number="03" title="Sending Schedule">
      <div className="field-with-hint">
        <label className="field">
          <span>Start Time</span>
          <input
            type="text"
            className={rules.errors.windowStart ? "input-invalid" : undefined}
            aria-invalid={rules.errors.windowStart ? true : undefined}
            aria-describedby="window-start-hint"
            value={draft.window_start ?? ""}
            onChange={(event) => setField("window_start", event.target.value)}
          />
        </label>
        <RuleError id="window-start-error" message={rules.errors.windowStart} />
        <p className="field-hint" id="window-start-hint">
          Use 24-hour format, for example 09:00. Applied in the lead&apos;s local time.
        </p>
      </div>
      <div className="field-with-hint">
        <label className="field">
          <span>End Time</span>
          <input
            type="text"
            className={rules.errors.windowEnd ? "input-invalid" : undefined}
            aria-invalid={rules.errors.windowEnd ? true : undefined}
            aria-describedby="window-end-hint"
            value={draft.window_end ?? ""}
            onChange={(event) => setField("window_end", event.target.value)}
          />
        </label>
        <RuleError id="window-end-error" message={rules.errors.windowEnd} />
        <p className="field-hint" id="window-end-hint">
          Emails are sent only between the start and end times, Monday to Friday.
        </p>
      </div>
      <div className="field-with-hint">
        <label className="field">
          <span>Follow-up Intervals (Days)</span>
          <input
            type="text"
            placeholder="0, 3, 7"
            className={rules.errors.gaps ? "input-invalid" : undefined}
            aria-invalid={rules.errors.gaps ? true : undefined}
            aria-describedby="sequence-gaps-hint"
            value={draft.sequence_day_gaps ?? ""}
            onChange={(event) => setField("sequence_day_gaps", event.target.value)}
          />
        </label>
        <RuleError id="sequence-gaps-error" message={rules.errors.gaps} />
        <p className="field-hint" id="sequence-gaps-hint" aria-live="polite">
          {describeCadence(draft.sequence_day_gaps ?? "")} Each number is the wait after the
          previous step. Reps can ask for a different schedule per campaign; you approve it.
        </p>
      </div>
      <p className="field-hint admin-form-span">
        Leads who opted out are never emailed, whatever is set on this page.
      </p>
      </LimitsSection>

      </fieldset>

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

      {!readOnly && (
      <div className="card-footer">
        {rules.hasErrors && <SaveBlockedNotice message={SAVE_BLOCKED_MESSAGE} />}
        <button className="button" type="submit" disabled={busy || rules.hasErrors}>
          Save limits
        </button>
      </div>
      )}
    </form>
  );
}
