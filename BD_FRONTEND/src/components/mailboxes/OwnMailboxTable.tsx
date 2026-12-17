"use client";

/**
 * The table of the caller's own mailboxes (task T-548, replaces the card list of M7-B5).
 *
 * Needed so a rep and an admin see their connections in the same table the design shows (email,
 * owner, provider, status, actions) with the server's status badge, the reconnect flag and the
 * admin's note. Holds no rule: `lib/mailboxes/mailboxes.ts` picks the words and which buttons
 * show, the screen owns the requests and the server enforces access.
 */
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import { formatDateIST } from "@/lib/datetime";
import {
  canConnect,
  canDisconnect,
  canMakePrimary,
  decisionNote,
  providerLabel,
  statusLabel,
  statusTone,
} from "@/lib/mailboxes/mailboxes";
import type { OwnConnectionResponse } from "@/lib/mailboxes/api";

/** Small envelope icon in front of the address. */
function EnvelopeIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true" style={{ marginRight: 8, verticalAlign: "middle" }}>
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="m3 7 9 6 9-6" />
    </svg>
  );
}

/** Renders the rows; the buttons call back into the screen. */
export default function OwnMailboxTable({
  items,
  ownerLabel,
  busy,
  addressHeader,
  disconnectStyle,
  onConnect,
  onDisconnect,
  onMakePrimary,
}: Readonly<{
  items: readonly OwnConnectionResponse[];
  /** Who owns every row (the signed-in user), already formatted. */
  ownerLabel: string;
  /** True while any connect or disconnect request is running. */
  busy: boolean;
  /** "Email address" in the rep view, "Mailbox" in the admin card. */
  addressHeader: string;
  /** "link" is the muted red text of the rep view, "button" the outlined button of the admin card. */
  disconnectStyle: "link" | "button";
  onConnect: () => void;
  onDisconnect: (item: OwnConnectionResponse) => void;
  /** Makes this mailbox the one approval-request emails are sent from. */
  onMakePrimary: (item: OwnConnectionResponse) => void;
}>) {
  const connectedCount = items.filter(
    (item) => item.connection_status === "pending_approval" || item.connection_status === "approved",
  ).length;
  return (
    <div className="campaign-table-scroll">
      <table className="data-table ui-data-table">
        <thead>
          <tr>
            <th scope="col">{addressHeader}</th>
            <th scope="col">Owner</th>
            <th scope="col">Provider</th>
            <th scope="col">Status</th>
            <th scope="col">Actions</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => {
            const note = decisionNote(item);
            return (
              <tr key={item.mailbox_id} aria-label={item.address}>
                <td className="campaign-cell-primary">
                  <EnvelopeIcon />
                  {item.address}
                  {item.connected_at && <div className="muted">Connected on {formatDateIST(item.connected_at)}</div>}
                  {!item.is_active && <div className="muted">Switched off by an admin</div>}
                  {note && (
                    // Plain text only: the note is admin-written and never injected as HTML.
                    <div>
                      <strong>Admin note:</strong> {note}
                    </div>
                  )}
                </td>
                <td>{ownerLabel}</td>
                <td>{providerLabel(item.connection_status)}</td>
                <td>
                  <Badge tone={statusTone(item.connection_status)}>{statusLabel(item.connection_status)}</Badge>{" "}
                  {item.needs_reconnect && <Badge tone="warning">Needs reconnect</Badge>}{" "}
                  {item.is_primary && <Badge tone="info">Primary</Badge>}
                </td>
                <td>
                  <div className="row-actions">
                    {/* A mailbox that never connected is connected from the page's top button. */}
                    {canConnect(item) && item.connection_status !== "not_connected" && (
                      <Button size="sm" variant="primary" disabled={busy} onClick={onConnect}>
                        Reconnect Outlook
                        <span className="visually-hidden"> for {item.address}</span>
                      </Button>
                    )}
                    {canMakePrimary(item, connectedCount) && (
                      <Button size="sm" variant="secondary" disabled={busy} onClick={() => onMakePrimary(item)}>
                        Make primary
                        <span className="visually-hidden"> {item.address}</span>
                      </Button>
                    )}
                    {canDisconnect(item) && (
                      <Button
                        size="sm"
                        variant={disconnectStyle === "link" ? "tertiary" : "secondary"}
                        style={disconnectStyle === "link" ? { color: "#dc2626" } : undefined}
                        disabled={busy}
                        onClick={() => onDisconnect(item)}
                      >
                        Disconnect
                        <span className="visually-hidden"> {item.address}</span>
                      </Button>
                    )}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
