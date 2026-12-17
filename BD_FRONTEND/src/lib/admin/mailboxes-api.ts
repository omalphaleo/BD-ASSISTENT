/**
 * The approvals card's door to the generated API client (task M7-B6).
 *
 * Needed because every call must go through the runtime setup of `lib/api-client.ts` (base URL,
 * session cookie, CSRF header, redirect on 401). Importing it here applies that setup, and this
 * module re-exports only the approval functions and types the Admin Mailboxes screen uses, so a
 * backend schema change that breaks one fails `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  approveMailboxApprovalsMailboxIdApprovePost,
  listApprovalsMailboxApprovalsGet,
  rejectMailboxApprovalsMailboxIdRejectPost,
  revokeMailboxApprovalsMailboxIdRevokePost,
} from "@/lib/api/sdk.gen";
export type { ApprovalItemResponse, MailboxConnectionStatus } from "@/lib/api/types.gen";
