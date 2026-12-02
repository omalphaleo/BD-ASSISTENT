"use client";

/**
 * The test-recipient allow-list of the admin (task M5-A9).
 *
 * Needed because until real sending is switched on only these exact addresses are valid
 * destinations (D-081); an admin adds an internal mailbox before a demo here. Addresses are
 * edited locally (add box, remove buttons) and saved together with one Save, which sends the
 * whole list with the loaded version. Wildcards and domains are not allowed. The server
 * validates again; error texts never repeat an address.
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
    <section aria-label="Test recipients">
      <p>
        Until real sending is switched on, emails are only valid for these exact addresses (D-081).
      </p>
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

      <form className="settings-form" onSubmit={add} aria-label="Add a test recipient">
        <label className="field">
          <span>Add an address</span>
          <input type="text" value={typed} onChange={(event) => setTyped(event.target.value)} />
        </label>
        <div className="card-footer">
          <button className="button button-secondary" type="submit" disabled={busy}>
            Add to list
          </button>
        </div>
      </form>

      {addresses.length === 0 ? (
        <p>No test recipients yet. Nothing can be delivered until one is added.</p>
      ) : (
        <ul>
          {addresses.map((address) => (
            <li key={address}>
              {address}{" "}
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

      <div className="card-footer">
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
