/**
 * Display helpers for the own-Mailboxes screen (task M7-B5).
 *
 * Needed so every status, button, return reason and error text is decided in one pure, testable
 * place. It only turns what the server says (`connection_status`, `needs_reconnect`, a fixed
 * reason code, an HTTP status) into words and button choices; the server owns every rule
 * (approval, who may connect, what a disconnect does). Hiding a button here is not access control.
 */
import type { UserRole } from "@/lib/api-client";
import type { StatusTone } from "@/lib/status";

import type { MailboxConnectionStatus, OwnConnectionResponse } from "./api";

/** Query parameter the backend callback adds on success (`?connected=1`, M7-D11). */
export const CONNECTED_PARAM = "connected";
/** Query parameter the backend callback adds on failure (`?error=<reason>`). */
export const ERROR_PARAM = "error";

/** Roles that may connect a mailbox (mirrors CONNECT_OWN_MAILBOX; the server enforces it, M7-D14). */
export const MAILBOX_ROLES: readonly UserRole[] = ["rep", "admin"];

const STATUS_LABELS: Record<MailboxConnectionStatus, string> = {
  not_connected: "Not connected",
  pending_approval: "Pending Approval",
  approved: "Approved",
  rejected: "Rejected",
  revoked: "Revoked",
};

const STATUS_TONES: Record<MailboxConnectionStatus, StatusTone> = {
  not_connected: "neutral",
  pending_approval: "warning",
  approved: "success",
  rejected: "danger",
  revoked: "danger",
};

/** Badge text for the server's connection status. */
export function statusLabel(status: MailboxConnectionStatus): string {
  return STATUS_LABELS[status];
}

/** Badge tone for the server's connection status. */
export function statusTone(status: MailboxConnectionStatus): StatusTone {
  return STATUS_TONES[status];
}

/** Provider column text: every connected mailbox signed in through Microsoft (T-548). */
export function providerLabel(status: MailboxConnectionStatus): string {
  return status === "not_connected" ? "Not connected" : "Microsoft 365 (OAuth)";
}

/** True when the user may connect Outlook (or reconnect) for this mailbox. */
export function canConnect(item: OwnConnectionResponse): boolean {
  return (
    item.connection_status === "not_connected" ||
    item.connection_status === "rejected" ||
    item.connection_status === "revoked" ||
    item.needs_reconnect
  );
}

/** True when there is a connection (or a decision) the user may remove. */
export function canDisconnect(item: OwnConnectionResponse): boolean {
  return item.connection_status !== "not_connected";
}

/**
 * True when "Make primary" is offered: the mailbox is connected, switched on and not already the
 * primary one, and the user has more than one connected mailbox (otherwise there is no choice).
 * The server re-checks all of it.
 */
export function canMakePrimary(item: OwnConnectionResponse, connectedCount: number): boolean {
  const connected = item.connection_status === "pending_approval" || item.connection_status === "approved";
  return connected && item.is_active && !item.is_primary && connectedCount > 1;
}

/** The admin's note is only worth showing for a decision against the mailbox. */
export function decisionNote(item: OwnConnectionResponse): string | null {
  const against = item.connection_status === "rejected" || item.connection_status === "revoked";
  return against && item.status_note ? item.status_note : null;
}

/** Title of the disconnect confirmation. */
export function disconnectTitle(address: string): string {
  return `Disconnect ${address}?`;
}

/** Body of the disconnect confirmation; the re-approval sentence applies to Reps only. */
export function disconnectWarning(item: OwnConnectionResponse, role: UserRole): string {
  const parts: string[] = [];
  if (item.connection_status === "approved" || item.connection_status === "pending_approval") {
    parts.push("Emails queued from this mailbox will be held until it is connected and approved again.");
  }
  if (role === "rep") parts.push("After reconnecting, an admin must approve the mailbox again.");
  return parts.length > 0 ? parts.join(" ") : "The Microsoft connection of this mailbox will be removed.";
}

const GENERIC_CONNECT_ERROR = "Could not connect the mailbox. Please try again.";

/** Plain-language text for each fixed reason the backend callback can send back. */
const RETURN_REASON_TEXT: Record<string, string> = {
  consent_denied: "Microsoft sign-in was cancelled or not allowed. Try again and accept the permissions.",
  microsoft_unavailable: "Microsoft is not responding. Please try again in a few minutes.",
  code_rejected: "Microsoft did not accept the sign-in. Please try again.",
  state_invalid: "The sign-in could not be verified. Please start again.",
  state_reused: "That sign-in link was already used. Please start again.",
  state_expired: "The sign-in took too long. Please start again.",
  scope_mismatch: "Microsoft did not grant the permissions this app needs. Please try again.",
  no_mailbox: "That Microsoft account has no Outlook mailbox.",
  mailbox_owned_elsewhere: "This mailbox is already linked to another user.",
  account_in_use: "This Microsoft account is already linked to another user.",
  token_storage_failed: "Mailbox connections are unavailable. Please contact an admin.",
  graph_not_enabled: "Microsoft mail is not enabled in this environment.",
};

/** Message for `?error=<reason>`; an unknown reason gets the generic text, never the raw value. */
export function describeReturnReason(reason: string): string {
  return Object.hasOwn(RETURN_REASON_TEXT, reason) ? RETURN_REASON_TEXT[reason] : GENERIC_CONNECT_ERROR;
}

/** Message for a failed `POST /connect` by HTTP status (409 mock mode, 503 no key). */
export function describeConnectFailure(status: number | undefined): string {
  if (status === 409) return RETURN_REASON_TEXT.graph_not_enabled;
  if (status === 503) return RETURN_REASON_TEXT.token_storage_failed;
  return GENERIC_CONNECT_ERROR;
}

/** Message for a failed list or disconnect call by HTTP status. */
export function describeMailboxFailure(status: number | undefined): string {
  if (status === 404) return "That mailbox no longer exists. Refresh the list.";
  if (status === 403) return "You do not have permission to do that.";
  return "Something went wrong. Please try again.";
}

/**
 * True when the URL the server returned is safe to navigate to: an absolute https URL.
 *
 * Defensive only; the server builds the Microsoft sign-in URL, but the browser must never be
 * sent anywhere else (for example a `javascript:` value) because of a malformed response.
 */
export function isSafeAuthorizeUrl(value: unknown): value is string {
  if (typeof value !== "string") return false;
  try {
    return new URL(value).protocol === "https:";
  } catch {
    return false;
  }
}
