/**
 * The Replies screens' door to the generated API client (task M6-B6).
 *
 * Needed because every call must go through the runtime setup of `lib/api-client.ts` (base URL,
 * session cookie, CSRF header, redirect on 401). Importing it here applies that setup, and this
 * module re-exports only the generated functions and types these screens use, so a backend schema
 * change that breaks one fails `npm run typecheck` here first. Holds no logic.
 */
import "@/lib/api-client";

export {
  getReplyRepliesReplyIdGet,
  labelReplyRepliesReplyIdLabelPost,
  listOutboxOutboxGet,
  listRepliesRepliesGet,
  markReplyHandledRepliesReplyIdHandledPost,
  simulateReplyRepliesSimulatePost,
} from "@/lib/api/sdk.gen";
export type {
  CampaignListResponse,
  HandleRequest,
  OutboxItem,
  OutboxListResponse,
  SimulateAccepted,
  ReplyCategory,
  ReplyDetail,
  ReplyListItem,
  ReplyListResponse,
  ReplyProblemResponse,
  ThreadEntry,
} from "@/lib/api/types.gen";
