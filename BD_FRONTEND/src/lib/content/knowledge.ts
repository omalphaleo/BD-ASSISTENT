/**
 * Display and filter helpers for the Knowledge base screen (task M4-A5, D-088).
 *
 * Needed so the labels, the embedding wording and the in-browser filters of the list live in
 * one tested place instead of inside the component. Presentation only: the server decides who
 * may create, edit, approve or retire an item, what the lifecycle allows and whether an item
 * is retrievable by the AI, so nothing here checks a role or a state change.
 */
import type {
  EmbeddingStatus,
  IndustryProfileKey,
  KnowledgeItemResponse,
  KnowledgeItemStatus,
  KnowledgeItemType,
  SizeProfileKey,
} from "@/lib/content/api";

/** The status tabs of the list; "all" sends no status to the server. */
export const STATUS_TABS: ReadonlyArray<{ value: KnowledgeItemStatus | "all"; label: string }> = [
  { value: "all", label: "All" },
  { value: "draft", label: "Draft" },
  { value: "approved", label: "Approved" },
  { value: "retired", label: "Retired" },
];

export const STATUS_LABELS: Record<KnowledgeItemStatus, string> = {
  draft: "Draft",
  approved: "Approved",
  retired: "Retired",
};

export const TYPE_LABELS: Record<KnowledgeItemType, string> = {
  solution: "Solution description",
  case_study: "Case study",
};

export const SIZE_LABELS: Record<SizeProfileKey, string> = {
  smb: "SMB",
  mid_market: "Mid-market",
  enterprise: "Enterprise",
};

export const INDUSTRY_LABELS: Record<IndustryProfileKey, string> = {
  manufacturing: "Manufacturing",
  real_estate: "Real Estate",
  retail: "Retail",
  hospitality: "Hospitality",
  healthcare: "Healthcare",
  it_services: "IT/Services",
  general: "General",
};

const EMBEDDING_LABELS: Record<EmbeddingStatus, string> = {
  embedded: "Embedded",
  pending: "Embedding pending",
  stale: "Embedding out of date",
  failed: "Embedding failed",
};

/** Names the embedding state of an item; drafts and retired items have none. */
export function embeddingLabel(item: KnowledgeItemResponse): string {
  if (item.status === "draft") return "Not embedded (draft)";
  if (item.status === "retired") return "Not used (retired)";
  if (!item.embedding_status) return "—";
  const label = EMBEDDING_LABELS[item.embedding_status];
  return item.embedding_status === "failed" && item.embedding_error_class
    ? `${label} (${item.embedding_error_class})`
    : label;
}

/**
 * Explains what an admin can do about an approved item that is not yet usable, or null when
 * nothing needs saying. The AI only uses items that are approved and embedded.
 */
export function embeddingNote(item: KnowledgeItemResponse): string | null {
  if (item.status !== "approved") return null;
  if (item.embedding_status === "pending") {
    return "The embedding is being created. Refresh the list in a moment.";
  }
  if (item.embedding_status === "failed" || item.embedding_status === "stale") {
    return "The AI does not use this item until it is edited and approved again.";
  }
  return null;
}

/** The in-browser filters of the list (the status tab is a server filter, not part of this). */
export type KnowledgeFilters = {
  search: string;
  type: KnowledgeItemType | "";
  size: SizeProfileKey | "";
  industry: IndustryProfileKey | "";
};

export const EMPTY_KNOWLEDGE_FILTERS: KnowledgeFilters = {
  search: "",
  type: "",
  size: "",
  industry: "",
};

/** Applies the title search and the type, size and industry filters to the loaded items. */
export function filterKnowledgeItems(
  items: readonly KnowledgeItemResponse[],
  filters: KnowledgeFilters,
): KnowledgeItemResponse[] {
  const needle = filters.search.trim().toLowerCase();
  return items.filter(
    (item) =>
      (needle === "" || item.title.toLowerCase().includes(needle)) &&
      (filters.type === "" || item.type === filters.type) &&
      (filters.size === "" || item.size_tags.includes(filters.size)) &&
      (filters.industry === "" || item.industry_tags.includes(filters.industry)),
  );
}

/** Lists an item's tags in words ("SMB, Healthcare"), or a dash when it has none. */
export function tagSummary(item: KnowledgeItemResponse): string {
  const tags = [
    ...item.size_tags.map((tag) => SIZE_LABELS[tag] ?? tag),
    ...item.industry_tags.map((tag) => INDUSTRY_LABELS[tag] ?? tag),
  ];
  return tags.length > 0 ? tags.join(", ") : "—";
}
