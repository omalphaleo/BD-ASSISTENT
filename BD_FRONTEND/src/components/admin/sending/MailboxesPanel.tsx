"use client";

/**
 * The mailbox administration of the admin (task M5-A9).
 *
 * Separates the existing mailboxes table and the "Add a mailbox" form into two distinct cards,
 * styles Active/Inactive with status pills, and arranges Add fields in a compact 3-column grid.
 */
import { useState, type FormEvent } from "react";

import {
  createMailboxSendingMailboxesPost,
  listMailboxesSendingMailboxesGet,
  listUsersUsersGet,
  updateMailboxSendingMailboxesMailboxIdPatch,
  type MailboxResponse,
  type UserDetailResponse,
} from "@/lib/admin/api";
import { describeAdminFailure } from "@/lib/admin/sending";
import { useAdminLoaded } from "@/lib/admin/use-admin";

type Notice = { kind: "success" | "error"; text: string } | null;

/** Value of the "no owner" choice in the owner picker. */
const NO_OWNER = "";

/** Renders the mailbox list, the add form and the inline edit. */
export default function MailboxesPanel() {
  const mailboxes = useAdminLoaded(() => listMailboxesSendingMailboxesGet());
  const users = useAdminLoaded(() => listUsersUsersGet());
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editOwner, setEditOwner] = useState(NO_OWNER);
  const [address, setAddress] = useState("");
  const [name, setName] = useState("");
  const [owner, setOwner] = useState(NO_OWNER);
  const [active, setActive] = useState(true);

  if (mailboxes.loading || users.loading) return <p aria-live="polite">Loading the mailboxes…</p>;
  if (!mailboxes.data || !users.data) {
    return (
      <p className="notice notice-error" role="alert">
        {mailboxes.error ?? users.error}
      </p>
    );
  }
  const allUsers: UserDetailResponse[] = users.data;
  const reps = allUsers.filter((user) => user.role === "rep" && user.is_active);
  const ownerEmail = (id: string | null) =>
    id ? (allUsers.find((user) => user.id === id)?.email ?? "Unknown user") : "—";

  /** Runs one write; on success shows `success` and reloads the list, else the server's refusal. */
  async function run(
    call: () => Promise<{ data?: unknown; error?: unknown; response?: Response }>,
    success: string,
  ): Promise<boolean> {
    setBusy(true);
    setNotice(null);
    let ok = false;
    try {
      const result = await call();
      if (result.data) {
        ok = true;
        setNotice({ kind: "success", text: success });
        mailboxes.reload();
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
    return ok;
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    const created = await run(
      () =>
        createMailboxSendingMailboxesPost({
          body: {
            address: address.trim(),
            display_name: name.trim() || null,
            owner_id: owner === NO_OWNER ? null : owner,
            is_active: active,
          },
        }),
      "The mailbox was added.",
    );
    if (created) {
      setAddress("");
      setName("");
      setOwner(NO_OWNER);
      setActive(true);
    }
  }

  function startEdit(mailbox: MailboxResponse) {
    setEditingId(mailbox.id);
    setEditName(mailbox.display_name ?? "");
    setEditOwner(mailbox.owner_id ?? NO_OWNER);
    setNotice(null);
  }

  async function saveEdit(mailbox: MailboxResponse) {
    const saved = await run(
      () =>
        updateMailboxSendingMailboxesMailboxIdPatch({
          path: { mailbox_id: mailbox.id },
          body: {
            display_name: editName.trim() || null,
            owner_id: editOwner === NO_OWNER ? null : editOwner,
          },
        }),
      "The mailbox was updated.",
    );
    if (saved) setEditingId(null);
  }

  function toggleActive(mailbox: MailboxResponse) {
    void run(
      () =>
        updateMailboxSendingMailboxesMailboxIdPatch({
          path: { mailbox_id: mailbox.id },
          body: { is_active: !mailbox.is_active },
        }),
      mailbox.is_active ? "The mailbox was deactivated." : "The mailbox was activated.",
    );
  }

  /** Owner choices: active reps, plus the current owner if that user is not an active rep. */
  function ownerOptions(currentId: string) {
    const extra =
      currentId !== NO_OWNER && !reps.some((rep) => rep.id === currentId)
        ? [{ id: currentId, email: ownerEmail(currentId) }]
        : [];
    return [...reps, ...extra].map((user) => (
      <option key={user.id} value={user.id}>
        {user.email}
      </option>
    ));
  }

  return (
    <section className="admin-panel-stack" aria-label="Mailboxes">
      {notice && (
        <p
          className={`notice notice-${notice.kind}`}
          role={notice.kind === "error" ? "alert" : "status"}
        >
          {notice.text}
        </p>
      )}

      <div className="card ui-table-card">
        <div className="campaign-card-head">
          <h2 className="campaign-card-title">Mailboxes</h2>
          <span className="campaign-card-meta">
            {mailboxes.data.items.length} configured
          </span>
        </div>

        <div className="campaign-table-scroll">
          <table className="data-table ui-data-table">
            <thead>
              <tr>
                <th scope="col">Address</th>
                <th scope="col">Name</th>
                <th scope="col">Owner</th>
                <th scope="col">Status</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {mailboxes.data.items.length === 0 && (
                <tr>
                  <td colSpan={5}>No mailbox yet. Add the first one below.</td>
                </tr>
              )}
              {mailboxes.data.items.map((mailbox) =>
                editingId === mailbox.id ? (
                  <tr key={mailbox.id}>
                    <td className="campaign-cell-primary">{mailbox.address}</td>
                    <td>
                      <input
                        className="admin-inline-table-input"
                        aria-label="Display name"
                        type="text"
                        value={editName}
                        onChange={(event) => setEditName(event.target.value)}
                      />
                    </td>
                    <td>
                      <select
                        className="admin-inline-table-input"
                        aria-label="Owner"
                        value={editOwner}
                        onChange={(event) => setEditOwner(event.target.value)}
                      >
                        <option value={NO_OWNER}>No owner</option>
                        {ownerOptions(editOwner)}
                      </select>
                    </td>
                    <td>
                      <span className={mailbox.is_active ? "badge badge-ok" : "badge"}>
                        {mailbox.is_active ? "Active" : "Inactive"}
                      </span>
                    </td>
                    <td>
                      <div className="row-actions">
                        <button
                          className="button"
                          type="button"
                          disabled={busy}
                          onClick={() => void saveEdit(mailbox)}
                        >
                          Save
                        </button>
                        <button
                          className="button button-secondary"
                          type="button"
                          disabled={busy}
                          onClick={() => setEditingId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </td>
                  </tr>
                ) : (
                  <tr key={mailbox.id}>
                    <td className="campaign-cell-primary">{mailbox.address}</td>
                    <td>{mailbox.display_name ?? "—"}</td>
                    <td>{ownerEmail(mailbox.owner_id)}</td>
                    <td>
                      <span className={mailbox.is_active ? "badge badge-ok" : "badge"}>
                        {mailbox.is_active ? "Active" : "Inactive"}
                      </span>
                    </td>
                    <td>
                      <div className="row-actions">
                        <button
                          className="button button-secondary"
                          type="button"
                          disabled={busy}
                          onClick={() => startEdit(mailbox)}
                        >
                          Edit
                        </button>
                        <button
                          className="button button-secondary"
                          type="button"
                          disabled={busy}
                          onClick={() => toggleActive(mailbox)}
                        >
                          {mailbox.is_active ? "Deactivate" : "Activate"}
                        </button>
                      </div>
                    </td>
                  </tr>
                ),
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card admin-panel-card">
        <div className="admin-panel-head">
          <h2 className="admin-panel-title">Add a mailbox</h2>
        </div>
        <form
          className="admin-mailbox-form"
          onSubmit={(event) => void add(event)}
          aria-label="Add a mailbox"
        >
          <div className="admin-mailbox-grid">
            <label className="field">
              <span>Address</span>
              <input
                type="email"
                value={address}
                required
                onChange={(event) => setAddress(event.target.value)}
              />
            </label>
            <label className="field">
              <span>Display name (optional)</span>
              <input type="text" value={name} onChange={(event) => setName(event.target.value)} />
            </label>
            <label className="field">
              <span>Owner</span>
              <select value={owner} onChange={(event) => setOwner(event.target.value)}>
                <option value={NO_OWNER}>No owner</option>
                {ownerOptions(owner)}
              </select>
            </label>
          </div>
          <div className="card-footer admin-mailbox-footer">
            <label className="check-field">
              <input
                type="checkbox"
                checked={active}
                onChange={(event) => setActive(event.target.checked)}
              />
              <span>Active</span>
            </label>
            <button className="button" type="submit" disabled={busy}>
              Add mailbox
            </button>
          </div>
        </form>
      </div>
    </section>
  );
}
