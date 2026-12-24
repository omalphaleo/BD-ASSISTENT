"use client";

/**
 * Data hooks and action helpers for the Replies list and detail screens (task M6-B6) and the
 * Simulate reply screen (task M6-B7: sent-email picker and the simulate call).
 *
 * Needed so the screens only say "show me this page" or "mark this handled" and get the data or a
 * plain error text back. Loading reuses the Outbox `useLoaded` hook; the two actions return the
 * updated reply the server sends back. Calls the generated client through `lib/replies/api.ts`;
 * holds no rule (the server decides who may act and what a label does).
 */
import { useCampaignOptions, useLoaded, type OutboxView } from "@/lib/outbox/use-outbox";
import {
  getReplyRepliesReplyIdGet,
  labelReplyRepliesReplyIdLabelPost,
  listOutboxOutboxGet,
  listRepliesRepliesGet,
  markReplyHandledRepliesReplyIdHandledPost,
  simulateReplyRepliesSimulatePost,
  type CampaignListResponse,
  type HandleRequest,
  type OutboxListResponse,
  type ReplyCategory,
  type ReplyDetail,
  type ReplyListResponse,
  type ReplyProblemResponse,
  type SimulateAccepted,
} from "@/lib/replies/api";
import { describeSimulateFailure, SENT_EMAIL_PICKER_SIZE } from "@/lib/replies/simulate";
import { describeActionFailure, REPLIES_PAGE_SIZE, type ReplyFilters } from "@/lib/replies/replies";

/** The result of a reply action: the updated reply, or the text to show. */
export type ActionResult = Readonly<{ reply: ReplyDetail; error: null } | { reply: null; error: string }>;

/** One page of replies for the filters. */
export function useReplyList(filters: ReplyFilters): OutboxView<ReplyListResponse> {
  return useLoaded(JSON.stringify(filters), () =>
    listRepliesRepliesGet({
      query: {
        campaign_id: filters.campaign,
        category: filters.category,
        // "open" and "handled" map onto the API's boolean; no value means every reply.
        handled: filters.status === undefined ? undefined : filters.status === "handled",
        needs_attention: filters.needsLabel ? true : undefined,
        limit: REPLIES_PAGE_SIZE,
        offset: filters.page * REPLIES_PAGE_SIZE,
      },
    }),
  );
}

/** One reply with its whole conversation. */
export function useReplyDetail(replyId: string): OutboxView<ReplyDetail> {
  return useLoaded(replyId, () => getReplyRepliesReplyIdGet({ path: { reply_id: replyId } }));
}

/** Reads one reply again (after a refused action); null when it cannot be read. */
export async function loadReply(replyId: string): Promise<ReplyDetail | null> {
  try {
    const result = await getReplyRepliesReplyIdGet({ path: { reply_id: replyId } });
    return result.data ?? null;
  } catch {
    // The refusal message is already shown; keeping the old copy is enough.
    return null;
  }
}

/** The campaigns the user may see, for the filter dropdown. */
export function useReplyCampaignOptions(): OutboxView<CampaignListResponse> {
  return useCampaignOptions();
}

/** Turns a generated-client answer into an `ActionResult`. */
function toActionResult(result: {
  data?: ReplyDetail;
  error?: unknown;
  response?: Response;
}): ActionResult {
  if (result.data) return { reply: result.data, error: null };
  const code = (result.error as Partial<ReplyProblemResponse> | undefined)?.code;
  return { reply: null, error: describeActionFailure(result.response?.status, code) };
}

/** Marks the reply handled with the rep's choice; the server refuses a second handling. */
export async function markReplyHandled(
  replyId: string,
  choice: HandleRequest,
): Promise<ActionResult> {
  try {
    return toActionResult(
      await markReplyHandledRepliesReplyIdHandledPost({
        path: { reply_id: replyId },
        body: choice,
      }),
    );
  } catch {
    // No answer at all: a fixed message, no details.
    return { reply: null, error: describeActionFailure(undefined) };
  }
}

/** Labels an unclear or unclassified reply with one of the six real categories. */
export async function relabelReply(
  replyId: string,
  category: ReplyCategory,
): Promise<ActionResult> {
  try {
    return toActionResult(
      await labelReplyRepliesReplyIdLabelPost({
        path: { reply_id: replyId },
        body: { category },
      }),
    );
  } catch {
    return { reply: null, error: describeActionFailure(undefined) };
  }
}

/** The result of a simulate call: the stored reply, or the text to show. */
export type SimulateResult = Readonly<
  { accepted: SimulateAccepted; error: null } | { accepted: null; error: string }
>;

/** The newest sent emails (optionally of one campaign) for the Simulate reply picker. */
export function useSentEmails(campaign?: string): OutboxView<OutboxListResponse> {
  return useLoaded(`sent-emails:${campaign ?? ""}`, () =>
    listOutboxOutboxGet({
      query: { status: "sent", campaign_id: campaign, limit: SENT_EMAIL_PICKER_SIZE, offset: 0 },
    }),
  );
}

/** Stores a fake reply to one sent email; triage runs later in the worker (admin, test mode only). */
export async function simulateReply(
  messageId: string,
  body: string,
  subject?: string,
): Promise<SimulateResult> {
  try {
    const result = await simulateReplyRepliesSimulatePost({
      // An empty subject is not sent, so the server default ("Re: " plus the original) applies.
      body: { message_id: messageId, body, subject: subject || undefined },
    });
    if (result.data) return { accepted: result.data, error: null };
    const code = (result.error as Partial<ReplyProblemResponse> | undefined)?.code;
    return { accepted: null, error: describeSimulateFailure(result.response?.status, code) };
  } catch {
    // No answer at all: a fixed message, no details.
    return { accepted: null, error: describeSimulateFailure(undefined) };
  }
}
