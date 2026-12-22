/**
 * Pure helpers for the Admin mailbox approvals card (task M7-B6).
 *
 * Needed so status wording, the filter list, the note limit and the error sentences are plain,
 * testable functions and the components stay thin. Holds no business rule: which action is
 * allowed is decided by the server; these helpers only choose which buttons to offer.
 */
import type { BadgeTone } from "@/components/ui/Badge";
import type { MailboxConnectionStatus } from "@/lib/admin/mailboxes-api";
import { describeAdminFailure, problemOf } from "@/lib/admin/sending";

/** Longest reason the server accepts for a reject or revoke (MAX_NOTE_LENGTH in mailbox_approval.py). */
export const MAX_NOTE_LENGTH = 500;

/** Status the card opens on: requests waiting for a decision. */
export const DEFAULT_FILTER: MailboxConnectionStatus = "pending_approval";

/** Filter choices in display order; the server lists one status at a time. */
export const FILTERS: ReadonlyArray<{ id: MailboxConnectionStatus; label: string }> = [
  { id: "pending_approval", label: "Pending" },
  { id: "approved", label: "Approved" },
  { id: "rejected", label: "Rejected" },
  { id: "revoked", label: "Revoked" },
];

const STATUS_LABEL: Record<MailboxConnectionStatus, string> = {
  not_connected: "Not connected",
  pending_approval: "Pending Approval",
  approved: "Approved",
  rejected: "Rejected",
  revoked: "Revoked",
};

const STATUS_TONE: Record<MailboxConnectionStatus, BadgeTone> = {
  not_connected: "neutral",
  pending_approval: "warning",
  approved: "success",
  rejected: "danger",
  revoked: "danger",
};

/** Role names as the Mailboxes tables show them (T-548). */
const ROLE_LABEL: Record<string, string> = { rep: "User", admin: "Admin" };

/** Plain-language name of a role; unknown roles are shown as sent. */
export function roleLabel(role: string): string {
  return ROLE_LABEL[role] ?? role;
}

/** The user fields the owner columns read (a subset of the generated user type). */
export type OwnerUser = Readonly<{ id: string; name: string | null; email: string; role: string }>;

/** A user's display name: the saved name, else the part of the email before the "@". */
export function ownerName(user: OwnerUser): string {
  return user.name?.trim() || user.email.split("@")[0];
}

/** Plain-language name of a connection status. */
export function statusLabel(status: MailboxConnectionStatus): string {
  return STATUS_LABEL[status];
}

/** Badge colour of a connection status (the text always says it too). */
export function statusTone(status: MailboxConnectionStatus): BadgeTone {
  return STATUS_TONE[status];
}

/** Approve and Reject are offered only on a pending request. */
export function canDecide(status: MailboxConnectionStatus): boolean {
  return status === "pending_approval";
}

/** Revoke is offered only on an approved mailbox. */
export function canRevoke(status: MailboxConnectionStatus): boolean {
  return status === "approved";
}

/** The fields the tab rules read. */
type TabMailbox = Readonly<{ connection_status: MailboxConnectionStatus; is_disconnected?: boolean }>;

/**
 * The rows one tab shows. A mailbox its owner disconnected is history: it is listed only under
 * "Revoked" and left out of every other tab and count (T-665).
 */
export function mailboxesForTab<Row extends TabMailbox>(
  items: readonly Row[],
  tab: MailboxConnectionStatus | "all",
): Row[] {
  return items.filter((item) => {
    if (item.is_disconnected) return tab === "revoked";
    return tab === "all" || item.connection_status === tab;
  });
}

/** Codes whose cause is a stale list, so the card reloads to show the real state. */
const STALE_CODES = new Set(["invalid_transition", "mailbox_not_found", "mailbox_disconnected"]);

/** True when a failed decision means the list is out of date. */
export function isStaleFailure(error: unknown): boolean {
  const { code } = problemOf(error);
  return code !== undefined && STALE_CODES.has(code);
}

/** Fixed sentences for the refusal codes of the approval routes. */
const APPROVAL_FAILURE_BY_CODE: Record<string, string> = {
  invalid_transition: "This request was already decided or changed. The list was refreshed.",
  mailbox_not_found: "That mailbox no longer exists. The list was refreshed.",
  mailbox_inactive: "The mailbox is deactivated. Activate it before approving.",
  owner_inactive: "The mailbox owner is missing or inactive, so it cannot be approved.",
  mailbox_disconnected: "This mailbox is disconnected. The owner must connect it again.",
  note_invalid: `Give a reason of 1 to ${MAX_NOTE_LENGTH} characters.`,
};

/** Plain-language text for a failed approval call; `status` is undefined when no answer arrived. */
export function describeApprovalFailure(status: number | undefined, error: unknown): string {
  const { code } = problemOf(error);
  if (status !== undefined && code && APPROVAL_FAILURE_BY_CODE[code]) {
    return APPROVAL_FAILURE_BY_CODE[code];
  }
  return describeAdminFailure(status, error);
}
