"use client";

/**
 * The "All Mailboxes" master directory of the Admin Mailboxes page (M5-A9, M7-B6, T-548, T-612).
 *
 * Needed so an Admin sees every mailbox in the system with its owner, role and status, and acts
 * on a row: Approve or Reject a pending one, Deactivate or Activate and Disconnect an approved
 * one (a revoke with a written reason, or the plain disconnect when it is the admin's own).
 * Since T-612 this one table also replaces the old Approval Queue: status tabs in the card header
 * (All, Pending with its count, Approved, Rejected, Revoked) filter the rows; rejected and revoked
 * rows are read-only. A mailbox its owner disconnected is listed under Revoked only, as
 * "Disconnected" and with no action (T-665). A collapsed form below still adds a mailbox by hand
 * for mock mode, where there is no Microsoft sign-in. Holds no rule: the server decides every result.
 */
import { useState, type FormEvent } from "react";

import { useMailboxDecisions } from "@/components/admin/mailboxes/useMailboxDecisions";
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import SegmentedControl from "@/components/ui/SegmentedControl";
import {
  createMailboxSendingMailboxesPost,
  listMailboxesSendingMailboxesGet,
  updateMailboxSendingMailboxesMailboxIdPatch,
  type MailboxResponse,
} from "@/lib/admin/api";
import type { MailboxConnectionStatus } from "@/lib/admin/mailboxes-api";
import {
  DEFAULT_FILTER,
  FILTERS,
  canDecide,
  canRevoke,
  mailboxesForTab,
  ownerName,
  roleLabel,
  statusLabel,
  statusTone,
  type OwnerUser,
} from "@/lib/admin/mailboxes";
import { describeAdminFailure } from "@/lib/admin/sending";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import { useCurrentUser } from "@/lib/auth-context";
import { formatDateTimeIST } from "@/lib/datetime";
import { disconnectTitle, providerLabel } from "@/lib/mailboxes/mailboxes";
import { disconnectMailbox } from "@/lib/mailboxes/use-mailboxes";

type Notice = { kind: "success" | "error"; text: string } | null;
type CallResult = { data?: unknown; error?: unknown; response?: Response };

/** Value of the "no owner" choice in the manual form's owner picker. */
const NO_OWNER = "";

/** The status tabs: "all" first, then the four connection statuses (so mailboxes with no connection stay reachable). */
type StatusTab = MailboxConnectionStatus | "all";
const ALL_TAB = "all" as const;

/** Rejected and revoked mailboxes are history: no row action is offered on them. */
function isReadOnlyStatus(status: MailboxConnectionStatus): boolean {
  return status === "rejected" || status === "revoked";
}

/** Renders the directory and, collapsed, the manual add form. */
export default function AllMailboxesCard({
  users,
  onChanged,
}: Readonly<{ users: readonly OwnerUser[]; onChanged?: () => void }>) {
  const me = useCurrentUser();
  const mailboxes = useAdminLoaded(() => listMailboxesSendingMailboxesGet());
  const [notice, setNotice] = useState<Notice>(null);
  const [busy, setBusy] = useState(false);
  const [ownDisconnect, setOwnDisconnect] = useState<MailboxResponse | null>(null);
  const [address, setAddress] = useState("");
  const [owner, setOwner] = useState(NO_OWNER);
  // null until the admin picks a tab; then the default depends on whether requests are waiting.
  const [chosenTab, setChosenTab] = useState<StatusTab | null>(null);
  const decisions = useMailboxDecisions(() => {
    mailboxes.reload();
    onChanged?.();
  });

  if (mailboxes.loading) return <p aria-live="polite">Loading the mailboxes…</p>;
  if (!mailboxes.data) {
    return (
      <p className="notice notice-error" role="alert">
        {mailboxes.error}
      </p>
    );
  }
  const allItems = mailboxes.data.items;
  const pendingCount = mailboxesForTab(allItems, DEFAULT_FILTER).length;
  // Open on Pending only while requests are waiting, otherwise on All.
  const tab: StatusTab = chosenTab ?? (pendingCount > 0 ? DEFAULT_FILTER : ALL_TAB);
  const items = mailboxesForTab(allItems, tab);
  const tabOptions = [
    { id: ALL_TAB, label: "All" },
    ...FILTERS.map((option) =>
      option.id === DEFAULT_FILTER ? { ...option, label: `${option.label} (${pendingCount})` } : option,
    ),
  ];
  const userOf = (id: string | null) => users.find((user) => user.id === id);

  /** Runs one write call, then reloads the directory and tells the sections around it. */
  async function run(call: () => Promise<CallResult>, success: string): Promise<boolean> {
    setBusy(true);
    setNotice(null);
    let ok = false;
    try {
      const result = await call();
      if (result.data) {
        ok = true;
        setNotice({ kind: "success", text: success });
        mailboxes.reload();
        onChanged?.();
      } else {
        setNotice({ kind: "error", text: describeAdminFailure(result.response?.status, result.error) });
      }
    } catch {
      setNotice({ kind: "error", text: describeAdminFailure(undefined, undefined) });
    }
    setBusy(false);
    return ok;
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

  /** Disconnect: the admin's own mailbox uses the plain disconnect, anyone else's is revoked with a reason. */
  function disconnect(mailbox: MailboxResponse) {
    if (mailbox.owner_id === me.id) setOwnDisconnect(mailbox);
    else decisions.askRevoke({ mailbox_id: mailbox.id, address: mailbox.address });
  }

  async function confirmOwnDisconnect() {
    if (!ownDisconnect) return;
    setBusy(true);
    const result = await disconnectMailbox(ownDisconnect.id);
    setNotice(
      result.ok
        ? { kind: "success", text: `${ownDisconnect.address} was disconnected.` }
        : { kind: "error", text: result.error },
    );
    setOwnDisconnect(null);
    setBusy(false);
    mailboxes.reload();
    onChanged?.();
  }

  async function addManually(event: FormEvent) {
    event.preventDefault();
    const created = await run(
      () =>
        createMailboxSendingMailboxesPost({
          body: { address: address.trim(), display_name: null, owner_id: owner === NO_OWNER ? null : owner, is_active: true },
        }),
      "The mailbox was added.",
    );
    if (created) {
      setAddress("");
      setOwner(NO_OWNER);
    }
  }

  const shownNotice = notice ?? decisions.notice;
  const disabled = busy || decisions.busy;

  return (
    <section aria-label="All Mailboxes">
      <h2>All Mailboxes</h2>
      <div className="card ui-table-card">
        <div className="campaign-card-head">
          <SegmentedControl
            size="lg"
            label="Connection status"
            options={tabOptions}
            value={tab}
            onChange={(id) => setChosenTab(id as StatusTab)}
          />
        </div>
        {shownNotice && (
          <p className={`notice notice-${shownNotice.kind}`} role={shownNotice.kind === "error" ? "alert" : "status"}>
            {shownNotice.text}
          </p>
        )}
        <div className="campaign-table-scroll">
          <table className="data-table ui-data-table">
            <thead>
              <tr>
                <th scope="col">Email address</th>
                <th scope="col">Owner</th>
                <th scope="col">Role</th>
                <th scope="col">Provider</th>
                <th scope="col">Date</th>
                <th scope="col">Status</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {items.length === 0 && (
                <tr>
                  <td colSpan={7}>
                    {tab === ALL_TAB ? "No mailbox yet." : `No ${statusLabel(tab).toLowerCase()} mailboxes.`}
                  </td>
                </tr>
              )}
              {items.map((mailbox) => {
                const user = userOf(mailbox.owner_id);
                const target = { mailbox_id: mailbox.id, address: mailbox.address };
                return (
                  <tr key={mailbox.id}>
                    <td className="campaign-cell-primary">
                      {mailbox.address}
                      {!mailbox.is_active && <div className="muted">Inactive</div>}
                    </td>
                    <td>
                      {user ? ownerName(user) : "No owner"}
                      {/* The email is not in the design; screen readers and tests can still find the owner by it. */}
                      {user && <span className="visually-hidden"> {user.email}</span>}
                    </td>
                    <td>{user ? roleLabel(user.role) : "—"}</td>
                    <td>{providerLabel(mailbox.connection_status)}</td>
                    {/* The directory only has the creation date; it is the request date of a pending row. */}
                    <td>{formatDateTimeIST(mailbox.created_at)}</td>
                    <td>
                      {mailbox.is_disconnected ? (
                        <Badge tone="neutral">Disconnected</Badge>
                      ) : (
                        <Badge tone={statusTone(mailbox.connection_status)}>{statusLabel(mailbox.connection_status)}</Badge>
                      )}
                    </td>
                    <td>
                      <div className="row-actions mailbox-row-actions">
                        {canDecide(mailbox.connection_status) ? (
                          <>
                            <Button size="sm" variant="secondary" style={{ color: "#0f766e", borderColor: "#0f766e" }} disabled={disabled} onClick={() => decisions.approve(target)}>
                              Approve
                            </Button>
                            <Button size="sm" variant="secondary" style={{ color: "#dc2626", borderColor: "#dc2626" }} disabled={disabled} onClick={() => decisions.askReject(target)}>
                              Reject
                            </Button>
                          </>
                        ) : mailbox.is_disconnected || isReadOnlyStatus(mailbox.connection_status) ? null : (
                          <>
                            <Button size="sm" variant="secondary" disabled={disabled} onClick={() => toggleActive(mailbox)}>
                              {mailbox.is_active ? "Deactivate" : "Activate"}
                              <span className="visually-hidden"> {mailbox.address}</span>
                            </Button>
                            {canRevoke(mailbox.connection_status) && (
                              <Button size="sm" variant="secondary" disabled={disabled} onClick={() => disconnect(mailbox)}>
                                Disconnect
                                <span className="visually-hidden"> {mailbox.address}</span>
                              </Button>
                            )}
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <details>
          <summary>Add a mailbox manually (mock mode, no Microsoft sign-in)</summary>
          <form className="admin-mailbox-form" onSubmit={(event) => void addManually(event)} aria-label="Add a mailbox">
            <div className="admin-mailbox-grid">
              <label className="field">
                <span>Address</span>
                <input type="email" value={address} required onChange={(event) => setAddress(event.target.value)} />
              </label>
              <label className="field">
                <span>Owner</span>
                <select value={owner} onChange={(event) => setOwner(event.target.value)}>
                  <option value={NO_OWNER}>No owner</option>
                  {users
                    .filter((user) => user.role === "rep" || user.role === "admin")
                    .map((user) => (
                      <option key={user.id} value={user.id}>
                        {user.email}
                      </option>
                    ))}
                </select>
              </label>
            </div>
            <div className="card-footer admin-mailbox-footer">
              <button className="button" type="submit" disabled={disabled}>
                Add mailbox
              </button>
            </div>
          </form>
        </details>
      </div>
      {decisions.dialog}
      {ownDisconnect && (
        <ConfirmDialog
          title={disconnectTitle(ownDisconnect.address)}
          confirmLabel="Disconnect"
          busy={busy}
          onConfirm={confirmOwnDisconnect}
          onCancel={() => setOwnDisconnect(null)}
        >
          Emails queued from this mailbox will be held until it is connected and approved again.
        </ConfirmDialog>
      )}
    </section>
  );
}
