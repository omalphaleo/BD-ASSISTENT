"use client";

/**
 * The "Approval Queue (Connection requests)" section of the Admin Mailboxes page (M7-B6, T-548).
 *
 * Needed so an Admin can approve or reject a Rep's Microsoft mailbox connection and revoke an
 * approved one without leaving the page (plan 11.4, D-058). It lists one status at a time
 * (Pending first, with the pending count on the pill and a badge), runs each decision through
 * the shared decision hook and reloads, so a row moves between lists without a page reload. It
 * holds no rule: the server decides what is allowed and the card shows server status and refusals.
 */
import { useState } from "react";

import { useMailboxDecisions } from "@/components/admin/mailboxes/useMailboxDecisions";
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import SegmentedControl from "@/components/ui/SegmentedControl";
import {
  listApprovalsMailboxApprovalsGet,
  type ApprovalItemResponse,
  type MailboxConnectionStatus,
} from "@/lib/admin/mailboxes-api";
import {
  DEFAULT_FILTER,
  FILTERS,
  canDecide,
  canRevoke,
  ownerName,
  roleLabel,
  statusLabel,
  statusTone,
  type OwnerUser,
} from "@/lib/admin/mailboxes";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import { formatDateTimeIST } from "@/lib/datetime";

/** "Rep 2 (Representative)" when the owner is a known user, else the name or email the server sent. */
function ownerText(item: ApprovalItemResponse, users: readonly OwnerUser[]): string {
  const user = users.find((candidate) => candidate.id === item.owner_id);
  if (user) return `${ownerName(user)} (${roleLabel(user.role)})`;
  return item.owner_name ?? item.owner_email ?? "No owner";
}

/** One status list with its actions; remounted (by key) when the filter changes. */
function ApprovalsList({
  status,
  users,
  onDecided,
}: Readonly<{ status: MailboxConnectionStatus; users: readonly OwnerUser[]; onDecided: () => void }>) {
  const list = useAdminLoaded(() => listApprovalsMailboxApprovalsGet({ query: { status } }));
  const decisions = useMailboxDecisions(() => {
    list.reload();
    onDecided();
  });

  if (list.loading) return <p aria-live="polite">Loading the connection requests…</p>;
  if (!list.data) {
    return (
      <p className="notice notice-error" role="alert">
        {list.error}
      </p>
    );
  }
  const items = list.data.items;

  return (
    <>
      {decisions.notice && (
        <p
          className={`notice notice-${decisions.notice.kind}`}
          role={decisions.notice.kind === "error" ? "alert" : "status"}
        >
          {decisions.notice.text}
        </p>
      )}
      <div className="campaign-table-scroll">
        <table className="data-table ui-data-table">
          <thead>
            <tr>
              <th scope="col">Email</th>
              <th scope="col">Owner</th>
              <th scope="col">Request date</th>
              <th scope="col">Status</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 && (
              <tr>
                <td colSpan={5}>No {statusLabel(status).toLowerCase()} mailboxes.</td>
              </tr>
            )}
            {items.map((item) => (
              <tr key={item.mailbox_id}>
                <td className="campaign-cell-primary">{item.address}</td>
                <td>{ownerText(item, users)}</td>
                <td>{formatDateTimeIST(item.connected_at)}</td>
                <td>
                  <Badge tone={statusTone(item.connection_status)}>{statusLabel(item.connection_status)}</Badge>
                  {item.status_note && <div className="muted">{item.status_note}</div>}
                </td>
                <td>
                  <div className="row-actions">
                    {canDecide(item.connection_status) && (
                      <>
                        <Button size="sm" variant="secondary" style={{ color: "#0f766e", borderColor: "#0f766e" }} disabled={decisions.busy} onClick={() => decisions.approve(item)}>
                          Approve
                        </Button>
                        <Button size="sm" variant="secondary" style={{ color: "#dc2626", borderColor: "#dc2626" }} disabled={decisions.busy} onClick={() => decisions.askReject(item)}>
                          Reject
                        </Button>
                      </>
                    )}
                    {canRevoke(item.connection_status) && (
                      <Button size="sm" variant="danger" disabled={decisions.busy} onClick={() => decisions.askRevoke(item)}>
                        Revoke
                      </Button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {decisions.dialog}
    </>
  );
}

/** Renders the heading, the count, the filter pills and the list of the chosen status. */
export default function ApprovalsCard({
  users,
  onDecided,
}: Readonly<{ users: readonly OwnerUser[]; onDecided: () => void }>) {
  const [filter, setFilter] = useState<MailboxConnectionStatus>(DEFAULT_FILTER);
  // The pending count for the badge and the first pill, loaded on its own so it stays right
  // while another status is shown.
  const pending = useAdminLoaded(() => listApprovalsMailboxApprovalsGet({ query: { status: "pending_approval" } }));
  const pendingCount = pending.data?.items.length ?? 0;
  const options = FILTERS.map((option) =>
    option.id === DEFAULT_FILTER ? { ...option, label: `${option.label} (${pendingCount})` } : option,
  );

  return (
    <section aria-label="Approval Queue">
      <p>
      </p>
      <h2>Approval Queue (Connection requests)</h2>
      <div className="card ui-table-card" aria-label="Connection requests" role="region">
        <div className="campaign-card-head">
          <h3 className="campaign-card-title">
            Approval requests <Badge tone="neutral">{pendingCount} pending</Badge>
          </h3>
          <SegmentedControl
            label="Connection status"
            options={options}
            value={filter}
            onChange={(id) => setFilter(id as MailboxConnectionStatus)}
          />
        </div>
        <ApprovalsList
          key={filter}
          status={filter}
          users={users}
          onDecided={() => {
            pending.reload();
            onDecided();
          }}
        />
      </div>
    </section>
  );
}
