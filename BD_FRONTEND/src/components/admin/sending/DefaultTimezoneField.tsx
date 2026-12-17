"use client";

/**
 * The default time zone setting (task M5-A9, approved addition; read-only for reps, T-547).
 *
 * Needed because every lead and rep with no known zone is scheduled in this zone (D-014), so an
 * admin must be able to read and change it without calling the API by hand. It has its own
 * version and Save button (its own endpoint), separate from the limits form. The server checks
 * that the name is an exact IANA zone name; this field only sends what was typed.
 */
import { useState, type FormEvent } from "react";

import {
  getDefaultTimezoneSendingDefaultTimezoneGet,
  putDefaultTimezoneSendingDefaultTimezonePut,
  type DefaultTimezoneResponse,
} from "@/lib/admin/api";
import { describeAdminFailure, problemOf } from "@/lib/admin/sending";
import { useAdminLoaded } from "@/lib/admin/use-admin";

type Notice = { kind: "success" | "error"; text: string; list?: string[] } | null;

/** Loads the zone, then shows the field; a reload restarts it from the saved value. */
export default function DefaultTimezoneField({ readOnly = false }: Readonly<{ readOnly?: boolean }>) {
  const view = useAdminLoaded(() => getDefaultTimezoneSendingDefaultTimezoneGet());
  if (view.loading) return <p aria-live="polite">Loading the default time zone…</p>;
  if (!view.data) {
    return (
      <p className="notice notice-error" role="alert">
        {view.error}
      </p>
    );
  }
  return (
    <ZoneEditor key={view.generation} initial={view.data} onReload={view.reload} readOnly={readOnly} />
  );
}

/** The field with its own save and error handling. */
function ZoneEditor({
  initial,
  onReload,
  readOnly,
}: Readonly<{ initial: DefaultTimezoneResponse; onReload: () => void; readOnly: boolean }>) {
  const [saved, setSaved] = useState<DefaultTimezoneResponse>(initial);
  const [name, setName] = useState(initial.name);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [stale, setStale] = useState(false);
  const current = saved;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (readOnly) return; // a rep only views the zone; the server refuses their PUT too (T-547)
    setBusy(true);
    setNotice(null);
    try {
      const result = await putDefaultTimezoneSendingDefaultTimezonePut({
        body: { name: name.trim(), version: current.version },
      });
      if (result.data) {
        setSaved(result.data);
        setName(result.data.name);
        setNotice({ kind: "success", text: "The default time zone was saved." });
      } else {
        const problem = problemOf(result.error);
        setStale(problem.code === "version_conflict");
        setNotice({
          kind: "error",
          text: describeAdminFailure(result.response?.status, result.error),
          list: problem.problems,
        });
      }
    } catch {
      setNotice({ kind: "error", text: describeAdminFailure(undefined, undefined) });
    }
    setBusy(false);
  }

  return (
    <form className="settings-form admin-form" onSubmit={(event) => void save(event)} aria-label="Default time zone">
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
            Reload the current value
          </button>
        </p>
      )}
      <label className="field">
        <span>Default time zone (IANA name, for example Asia/Kolkata)</span>
        <input
          type="text"
          value={name}
          readOnly={readOnly}
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <p className="field-hint">
        Used for leads and reps that have no time zone of their own. It also decides the calendar
        day for the daily limits.
      </p>
      {!readOnly && (
      <div className="card-footer">
        <button className="button" type="submit" disabled={busy}>
          Save time zone
        </button>
      </div>
      )}
    </form>
  );
}
