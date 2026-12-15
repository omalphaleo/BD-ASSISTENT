"use client";
/** The admin panel for reply classification and SLA settings.

Needed so admins can adjust the three versioned reply settings without duplicating backend rules;
the panel reads server-owned bounds, shows the effective SLA timezone, and confirms unusual
thresholds before saving.
*/

import { useState, type FormEvent } from "react";

import {
  getReplySettingsAdminReplySettingsGet,
  putReplySettingsAdminReplySettingsPut,
  type ReplySettingsResponse,
} from "@/lib/api";
import { thresholdWarning, replySettingsFailure } from "@/lib/admin/reply-settings";
import { useAdminLoaded } from "@/lib/admin/use-admin";

type Notice = { kind: "success" | "error"; text: string } | null;

export default function ReplySettingsPanel() {
  const view = useAdminLoaded(() => getReplySettingsAdminReplySettingsGet());
  const [draft, setDraft] = useState<ReplySettingsResponse | null>(null);
  const [confirmWarnings, setConfirmWarnings] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);

  if (view.error) {
    return (
      <section className="card" aria-label="Reply settings">
        <p className="notice notice-error" role="alert">{view.error}</p>
        <button className="button" type="button" onClick={view.reload}>Retry</button>
      </section>
    );
  }
  const currentDraft = draft ?? view.data;
  if (!currentDraft) {
    return <section className="card" aria-label="Reply settings"><p>Loading reply settings…</p></section>;
  }

  const threshold = Number(currentDraft.confidence_threshold);
  const warning = thresholdWarning(threshold);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formDraft = currentDraft;
    if (!formDraft) return;
    if (warning && !confirmWarnings) {
      setConfirmWarnings(true);
      setNotice({ kind: "error", text: `${warning} Select Save again to confirm.` });
      return;
    }
    setBusy(true);
    setNotice(null);
    const result = await putReplySettingsAdminReplySettingsPut({
      body: {
        confidence_threshold: threshold,
        sla_business_hours_end: formDraft.sla_business_hours_end,
        sla_reminder_interval_minutes: formDraft.sla_reminder_interval_minutes,
        versions: formDraft.versions,
        confirm_warnings: confirmWarnings,
      },
    });
    setBusy(false);
    if (result.data) {
      setDraft(result.data);
      setConfirmWarnings(false);
      setNotice({ kind: "success", text: "Reply settings saved." });
      return;
    }
    setNotice({ kind: "error", text: replySettingsFailure(result.response?.status) });
    if (result.response?.status === 409) setConfirmWarnings(false);
  }

  return (
    <form className="card settings-form" onSubmit={(event) => void save(event)} aria-label="Reply settings">
      <div className="card-header">
        <div>
          <h1>Reply settings</h1>
          <p className="page-subtitle">Classification confidence and reply follow-up timing.</p>
        </div>
      </div>
      {notice && <p className={`notice notice-${notice.kind}`} role={notice.kind === "error" ? "alert" : "status"}>{notice.text}</p>}
      <label className="field">
        <span>Confidence threshold</span>
        <input
          type="number"
          min={currentDraft.bounds.confidence_threshold.min}
          max={currentDraft.bounds.confidence_threshold.max}
          step={currentDraft.bounds.confidence_threshold.step}
          value={threshold}
          onChange={(event) => setDraft({ ...currentDraft, confidence_threshold: Number(event.target.value) })}
        />
        <span className="field-hint">Below this confidence, a reply is sent for manual review.</span>
      </label>
      <label className="field">
        <span>Close of business</span>
        <input
          type="time"
          value={currentDraft.sla_business_hours_end}
          onChange={(event) => setDraft({ ...currentDraft, sla_business_hours_end: event.target.value })}
        />
        <span className="field-hint">SLA deadlines use {currentDraft.sla_timezone} local time.</span>
      </label>
      <label className="field">
        <span>Reminder interval (minutes)</span>
        <input
          type="number"
          min={currentDraft.bounds.sla_reminder_interval_minutes.min}
          max={currentDraft.bounds.sla_reminder_interval_minutes.max}
          step={currentDraft.bounds.sla_reminder_interval_minutes.step}
          value={currentDraft.sla_reminder_interval_minutes}
          onChange={(event) => setDraft({ ...currentDraft, sla_reminder_interval_minutes: Number(event.target.value) })}
        />
      </label>
      <div className="card-footer">
        <button className="button" type="submit" disabled={busy}>
          {busy ? "Saving…" : warning && confirmWarnings ? "Save and confirm warning" : "Save reply settings"}
        </button>
      </div>
    </form>
  );
}
