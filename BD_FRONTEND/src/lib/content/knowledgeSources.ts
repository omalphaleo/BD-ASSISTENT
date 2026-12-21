/**
 * Calls, types, labels and message helpers of the knowledge source screens (task T-610).
 *
 * Needed so the Add menu, the Review tab and the Sources tab share one place for the generated
 * `/knowledge-sources` and `/knowledge-candidates` calls and for the wording of statuses and
 * failures. Presentation only: the server decides who may act, which files are accepted, what the
 * filters hide and what a state change allows, and its fixed `detail` sentences (which never repeat
 * the uploaded text) are shown as they are.
 *
 * T-613 adds the website import: its calls, the page list calls, the address check, the labels of
 * source types and page states, and the wording of website failures. Still presentation only: the
 * server owns the allow-list, the address rules, the crawl limits and every state.
 *
 * T-616 adds the permanent delete call, the "Imported" wording of the finished status and the
 * wording of the "imported" and "deleted" toasts.
 */
import "@/lib/api-client";

import { readDetail } from "@/lib/content/messages";
import type {
  KnowledgePageState,
  SourceDeleteResponse,
  KnowledgeSourceStatus,
  KnowledgeSourceType,
  PageCounts,
} from "@/lib/api/types.gen";

export {
  addKnowledgeTextKnowledgeSourcesTextPost,
  addKnowledgeWebsiteKnowledgeSourcesWebsitePost,
  deleteKnowledgeSourceKnowledgeSourcesSourceIdDelete,
  listKnowledgeSourcePagesKnowledgeSourcesSourceIdPagesGet,
  resyncKnowledgeSourceKnowledgeSourcesSourceIdResyncPost,
  approveKnowledgeCandidateKnowledgeCandidatesCandidateIdApprovePost,
  bulkApproveKnowledgeCandidatesKnowledgeCandidatesBulkApprovePost,
  bulkRejectKnowledgeCandidatesKnowledgeCandidatesBulkRejectPost,
  listKnowledgeCandidatesKnowledgeCandidatesGet,
  listKnowledgeSourcesKnowledgeSourcesGet,
  listUsersUsersGet,
  rejectKnowledgeCandidateKnowledgeCandidatesCandidateIdRejectPost,
  rescueKnowledgeCandidateKnowledgeCandidatesCandidateIdRescuePost,
  retireKnowledgeSourceKnowledgeSourcesSourceIdRetirePost,
  retryKnowledgeSourceKnowledgeSourcesSourceIdRetryPost,
  uploadKnowledgeDocumentKnowledgeSourcesUploadPost,
} from "@/lib/api/sdk.gen";
export type {
  AutoRejectReason,
  CandidateBulkResponse,
  CandidateResponse,
  KnowledgePageState,
  KnowledgeSourceStatus,
  KnowledgeSourceType,
  PageCounts,
  PageListResponse,
  PageResponse,
  SourceDeleteResponse,
  SourceResponse,
  SourceUploadResponse,
} from "@/lib/api/types.gen";

/** The file types the upload dialog offers; the server still checks the real content. */
export const ACCEPTED_DOCUMENT_TYPES = ".pdf,.docx,.txt,.md";
/** Shown under the drop zone. The limit itself is the server's (KNOWLEDGE_UPLOAD_MAX_BYTES). */
export const UPLOAD_HINT = "PDF, DOCX, TXT or MD, up to 10 MB";
/** The pasted-text limit shown in the counter; the server enforces it (KNOWLEDGE_TEXT_MAX_CHARS). */
export const MAX_TEXT_CHARS = 200000;
/** Candidates per page in the Review tab. */
export const REVIEW_PAGE_SIZE = 25;
/** How often the Sources tab reloads while a source is still being processed. */
export const SOURCE_POLL_MS = 4000;

/** Pages per page in the Pages view. */
export const PAGE_LIST_SIZE = 25;
/** Helper text of the website dialog. */
export const WEBSITE_HELPER =
  "We read the public pages of your own website, politely, up to 100 pages. You review what we find before anything is used in emails.";
/** The wording of a source type in the Sources table. */
export const SOURCE_TYPE_LABEL: Record<KnowledgeSourceType, string> = {
  document: "Document",
  text: "Text",
  website: "Website",
};
/** Wording and badge tone of a page state in the Pages view. */
export const PAGE_STATE: Record<
  KnowledgePageState,
  Readonly<{ label: string; tone: "success" | "neutral" | "danger" | "warning" }>
> = {
  ok: { label: "OK", tone: "success" },
  skipped: { label: "Skipped", tone: "neutral" },
  failed: { label: "Failed", tone: "danger" },
  vanished: { label: "Vanished", tone: "warning" },
};

/** Status wording and badge tone of a source. */
export const SOURCE_STATUS: Record<
  KnowledgeSourceStatus,
  Readonly<{ label: string; tone: "neutral" | "info" | "success" | "danger" }>
> = {
  uploaded: { label: "Uploaded", tone: "neutral" },
  extracting: { label: "Extracting", tone: "info" },
  chunked: { label: "Chunked", tone: "info" },
  ready: { label: "Imported", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
};

/** True while the worker has not finished the source (the list keeps refreshing). */
export function isSourceInProgress(status: KnowledgeSourceStatus): boolean {
  return status === "uploaded" || status === "extracting" || status === "chunked";
}

/** "3 approved, 1 skipped" for a bulk answer. */
export function describeBulkResult(verb: string, result: { succeeded: number; skipped: number }): string {
  const skipped = result.skipped === 1 ? "1 was skipped" : `${result.skipped} were skipped`;
  return `${result.succeeded} ${verb}. ${skipped} (already decided or no longer available).`;
}

/** The message for a failed upload or paste; the server's fixed sentence wins when it sent one. */
export function describeUploadFailure(status: number | undefined, error: unknown): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  const detail = readDetail(error);
  if (status === 413) return detail ?? "The file is larger than the 10 MB limit.";
  if (status === 415) return detail ?? "This file type is not supported. Use PDF, DOCX, TXT or MD.";
  if (status === 422) return detail ?? "This file could not be read.";
  if (status === 403) return "Not permitted: only an admin can add knowledge sources.";
  return detail ?? "Something went wrong. Please try again.";
}

/** The message for a failed review or source action (approve, reject, retire, retry). */
export function describeActionFailure(status: number | undefined, error: unknown): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  if (status === 403) return "Not permitted: only an admin can do this.";
  if (status === 404) return "This item no longer exists. The list was refreshed.";
  if (status === 409) return readDetail(error) ?? "This item is in a state that does not allow that action.";
  if (status === 422) return readDetail(error) ?? "The text was not accepted.";
  return "Something went wrong. Please try again.";
}

/** A basic client-side check: the address must start with http:// or https:// (the server does the rest). */
export function looksLikeWebAddress(text: string): boolean {
  return /^https?:\/\/\S+$/i.test(text.trim());
}

/** The message for a failed website import; the server's fixed sentence wins when it sent one. */
export function describeWebsiteFailure(status: number | undefined, error: unknown): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  if (status === 403) return "Not permitted: only an admin can add knowledge sources.";
  const detail = readDetail(error);
  if (status === 422) {
    if (detail?.includes("list of domains")) {
      return `${detail} Only allowed company domains can be imported; use an address on your own website.`;
    }
    return detail ?? "This website address is not valid.";
  }
  return detail ?? "Something went wrong. Please try again.";
}

/** The page counts of a website source as short phrases ("23 fetched"); an empty list when unknown. */
export function describePageCounts(counts: PageCounts | null | undefined): string[] {
  if (!counts) return [];
  const parts = [
    `${counts.ok} fetched`,
    `${counts.skipped} skipped`,
    `${counts.failed} failed`,
    `${counts.vanished} vanished`,
  ];
  return counts.ok + counts.skipped + counts.failed + counts.vanished === 0 ? [] : parts;
}

/** The toast shown once when a source finishes while the admin is on the page. */
export function describeImported(name: string, waiting: number): string {
  if (waiting <= 0) return `Imported ${name}: no proof points found`;
  return `Imported ${name}: ${waiting} proof point${waiting === 1 ? "" : "s"} ready to review`;
}

/** The toast after a permanent delete, from the counts the server returns. */
export function describeDeleted(name: string, result: SourceDeleteResponse): string {
  const parts = [
    `${result.chunks_deleted} text part${result.chunks_deleted === 1 ? "" : "s"}`,
    `${result.candidates_deleted} proof point${result.candidates_deleted === 1 ? "" : "s"}`,
  ];
  if (result.pages_deleted > 0) parts.push(`${result.pages_deleted} page${result.pages_deleted === 1 ? "" : "s"}`);
  if (result.items_deleted > 0) {
    parts.push(`${result.items_deleted} approved item${result.items_deleted === 1 ? "" : "s"} deleted`);
  }
  if (result.items_retired > 0) {
    parts.push(`${result.items_retired} approved item${result.items_retired === 1 ? "" : "s"} retired because a campaign draft uses ${result.items_retired === 1 ? "it" : "them"}`);
  }
  return `Deleted ${name}: ${parts.join(", ")}.`;
}
