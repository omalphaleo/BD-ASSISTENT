/**
 * Display helpers and URL handling for the Replies screens (task M6-B6).
 *
 * Needed so the wording of reply categories, methods and states, the list filters kept in the
 * address bar and the failure texts live in one tested place instead of inside the components.
 * Presentation only: the server decides who sees which reply, who may act on it and what each
 * label does (D-093, D-105); nothing here checks a role or a rule.
 */
import { formatDateTimeIST } from "@/lib/datetime";
import type { ReplyCategory, ReplyListItem } from "@/lib/replies/api";
import { toneBadgeClass, type StatusTone } from "@/lib/status";

/** Rows per Replies page (same as the Outbox). */
export const REPLIES_PAGE_SIZE = 50;

/** Readable names of the eight reply categories. */
export const CATEGORY_LABELS: Record<ReplyCategory, string> = {
  interested: "Interested",
  not_now: "Not now",
  not_interested: "Not interested",
  out_of_office: "Out of office",
  wrong_person: "Wrong person",
  unsubscribe: "Unsubscribe",
  unclear: "Unclear",
  unclassified: "Unclassified",
};

/** Every category, for the list filter. */
export const CATEGORY_OPTIONS = Object.keys(CATEGORY_LABELS) as ReplyCategory[];

/** The six real categories a rep may pick when labeling (the API refuses unclear and unclassified). */
export const LABEL_OPTIONS: readonly ReplyCategory[] = CATEGORY_OPTIONS.filter(
  (category) => category !== "unclear" && category !== "unclassified",
);

/** Readable names of how a reply was classified. */
const METHOD_LABELS: Record<string, string> = {
  rule: "Fixed rule",
  ai: "AI",
  manual: "Labeled by a person",
};

/** The status filter of the list: only open replies, or only handled ones (none means all). */
export type HandledFilter = "open" | "handled";

const HANDLED_FILTERS: readonly HandledFilter[] = ["open", "handled"];

/** The label of a category, or the raw value if this build does not know it. */
export function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category as ReplyCategory] ?? category;
}

/** The label of a classification method, or the raw value if this build does not know it. */
export function methodLabel(method: string): string {
  return METHOD_LABELS[method] ?? method;
}

/** Badge colour family per category (display only; the server decides what each label does). */
const CATEGORY_TONES: Record<ReplyCategory, StatusTone> = {
  interested: "success",
  not_now: "info",
  not_interested: "neutral",
  out_of_office: "neutral",
  wrong_person: "neutral",
  unsubscribe: "danger",
  unclear: "warning",
  unclassified: "warning",
};

/** Badge classes for a category. */
export function categoryBadgeClass(category: string): string {
  return toneBadgeClass(CATEGORY_TONES[category as ReplyCategory] ?? "neutral");
}

/** Confidence as a whole percent ("82%"), or a dash when the result has none (rule, manual). */
export function confidenceLabel(confidence: number | null | undefined): string {
  return confidence === null || confidence === undefined ? "—" : `${Math.round(confidence * 100)}%`;
}

/** Formats a server timestamp as "YYYY-MM-DD HH:MM IST", or a dash when missing. */
export function formatWhen(value: string | null | undefined): string {
  return formatDateTimeIST(value);
}

/** The state shown for a reply: handled (with date), needs a label, or not handled yet. */
export function replyState(
  reply: Pick<ReplyListItem, "handled_at" | "needs_attention">,
): { label: string; badgeClass: string } {
  if (reply.handled_at) {
    return { label: `Handled ${formatWhen(reply.handled_at)}`, badgeClass: toneBadgeClass("success") };
  }
  if (reply.needs_attention) {
    return { label: "Needs a label", badgeClass: toneBadgeClass("warning") };
  }
  return { label: "Not handled", badgeClass: toneBadgeClass("neutral") };
}

/** The filters of the Replies list, as kept in the address bar. */
export type ReplyFilters = Readonly<{
  campaign?: string;
  category?: ReplyCategory;
  status?: HandledFilter;
  needsLabel: boolean;
  /** Zero-based page number. */
  page: number;
}>;

type Params = Readonly<Record<string, string | undefined>>;

/** Reads the filters from the address-bar parameters; unknown values are dropped. */
export function filtersFromParams(params: Params): ReplyFilters {
  const page = Number.parseInt(params.page ?? "0", 10);
  return {
    campaign: params.campaign || undefined,
    category: CATEGORY_OPTIONS.find((value) => value === params.category),
    status: HANDLED_FILTERS.find((value) => value === params.status),
    needsLabel: params.needs_label === "1",
    page: Number.isFinite(page) && page > 0 ? page : 0,
  };
}

/** The query string (with the leading "?", or empty) that stores the filters in the address bar. */
export function queryString(filters: ReplyFilters): string {
  const query = new URLSearchParams();
  if (filters.campaign) query.set("campaign", filters.campaign);
  if (filters.category) query.set("category", filters.category);
  if (filters.status) query.set("status", filters.status);
  if (filters.needsLabel) query.set("needs_label", "1");
  if (filters.page > 0) query.set("page", String(filters.page));
  const text = query.toString();
  return text ? `?${text}` : "";
}

/** Plain-language text for a failed reply action; `code` is the API's problem code when present. */
export function describeActionFailure(status: number | undefined, code?: string): string {
  if (status === undefined) return "Cannot reach the server. Please try again later.";
  if (status === 404) return "This reply was not found, or you cannot act on it.";
  if (status === 409 && code === "not_relabelable")
    return "Only an unclear or unclassified reply can be labeled.";
  if (status === 422) return "Pick one of the six real categories.";
  return "Something went wrong. Try again, and tell an admin if it keeps happening.";
}
