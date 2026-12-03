"use client";

/**
 * The test-recipient allow-list of the admin (task M5-A9).
 *
 * Wrapped in a structured card with an inline address + "Add to list" bar, a subtle bordered
 * empty-state box, and "Save list" aligned right in the card footer.
 */
import { useState, type FormEvent } from "react";

import {
  getTestRecipientsSendingTestRecipientsGet,
  putTestRecipientsSendingTestRecipientsPut,
  type TestRecipientsResponse,
} from "@/lib/admin/api";
import {
  describeAdminFailure,
  looksLikeAddress,
  normalizeAddress,
  problemOf,
} from "@/lib/admin/sending";
import { useAdminLoaded } from "@/lib/admin/use-admin";

type Notice = { kind: "success" | "error"; text: string; list?: string[] } | null;

/** Loads the allow-list, then shows the editor; a reload restarts it from the saved list. */
export default function TestRecipientsPanel() {
  const view = useAdminLoaded(() => getTestRecipientsSendingTestRecipientsGet());
  if (view.loading) return <p aria-live="polite">Loading the test recipients…</p>;
  if (!view.data) {
    return (
      <p className="notice notice-error" role="alert">
        {view.error}
      </p>
    );
  }
  return <RecipientsEditor key={view.generation} initial={view.data} onReload={view.reload} />;
}

/** The list editor with local add and remove and one whole-list save. */
function RecipientsEditor({
  initial,
  onReload,
}: Readonly<{ initial: TestRecipientsResponse; onReload: () => void }>) {
  const [saved, setSaved] = useState<TestRecipientsResponse>(initial);
  const [addresses, setAddresses] = useState<string[]>(initial.addresses);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [stale, setStale] = useState(false);
  const current = saved;
  const dirty =
    addresses.length !== current.addresses.length ||
    addresses.some((address, index) => address !== current.addresses[index]);

  function add(event: FormEvent) {
    event.preventDefault();
    const address = normalizeAddress(typed);
    if (!looksLikeAddress(address)) {
      setNotice({ kind: "error", text: "Enter one full email address. Wildcards and domains are not allowed." });
      return;
    }
    if (addresses.includes(address)) {
      setNotice({ kind: "error", text: "That address is already in the list." });
      return;
    }
    setAddresses([...addresses, address]);
    setTyped("");
    setNotice(null);
  }

  async function save() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await putTestRecipientsSendingTestRecipientsPut({
        body: { addresses, version: current.version },
      });
      if (result.data) {
        setSaved(result.data);
        setAddresses(result.data.addresses);
        setNotice({ kind: "success", text: "The test recipients were saved." });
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
    <section className="card admin-panel-card" aria-label="Test recipients">
      <div className="admin-panel-head">
        <h2 className="admin-panel-title">Test recipients</h2>
        <p className="admin-panel-subtitle">
          Until real sending is switched on, emails are only valid for these exact addresses (D-081).
        </p>
      </div>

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
            Reload the current list
          </button>
        </p>
      )}

      <form className="admin-inline-add" onSubmit={add} aria-label="Add a test recipient">
        <label className="field admin-inline-add-field">
          <span>Add an address</span>
          <input type="text" value={typed} onChange={(event) => setTyped(event.target.value)} />
        </label>
        <button className="button button-secondary admin-inline-add-btn" type="submit" disabled={busy}>
          Add to list
        </button>
      </form>

      {addresses.length === 0 ? (
        <div className="admin-empty-box">
          <p>No test recipients yet. Nothing can be delivered until one is added.</p>
        </div>
      ) : (
        <ul className="admin-recipient-list">
          {addresses.map((address) => (
            <li key={address} className="admin-recipient-item">
              <span className="admin-recipient-address">{address}</span>
              <button
                className="button button-secondary"
                type="button"
                disabled={busy}
                aria-label={`Remove ${address}`}
                onClick={() => setAddresses(addresses.filter((item) => item !== address))}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="card-footer card-footer-end">
        <button
          className="button"
          type="button"
          disabled={busy || !dirty}
          onClick={() => void save()}
        >
          Save list
        </button>
      </div>
    </section>
  );
}
