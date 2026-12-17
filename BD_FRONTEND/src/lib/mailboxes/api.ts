/**
 * The own-Mailboxes screen's door to the generated API client (task M7-B5).
 *
 * Needed because every call must go through the runtime setup of `lib/api-client.ts` (base URL,
 * session cookie, CSRF header, redirect on 401). Importing it here applies that setup, and this
 * module re-exports only the generated functions and types the screen uses, so a backend schema
 * change that breaks one fails `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  connectMailboxConnectionsConnectPost,
  disconnectMailboxConnectionsMailboxIdDisconnectPost,
  listOwnConnectionsMailboxConnectionsGet,
  makePrimaryMailboxConnectionsMailboxIdMakePrimaryPost,
} from "@/lib/api/sdk.gen";
export type { MailboxConnectionStatus, OwnConnectionResponse } from "@/lib/api/types.gen";
