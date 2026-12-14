/**
 * Unit tests for the content screens' helper functions (task M4-A5).
 *
 * Needed so the wording, the "send only what changed" bodies, the banned-word conversion, the
 * knowledge filters and the structure update builder cannot regress unnoticed. Pure functions:
 * no component is rendered and no request is sent. All values are synthetic.
 */
import { describe, expect, it } from "vitest";

import {
  changedFields,
  formatBannedWords,
  formatDateTime,
  formatSnapshotValue,
  parseBannedWords,
  parseLimit,
  sectionLabel,
} from "@/lib/content/config";
import {
  embeddingLabel,
  embeddingNote,
  filterKnowledgeItems,
  EMPTY_KNOWLEDGE_FILTERS,
  tagSummary,
} from "@/lib/content/knowledge";
import { describeContentFailure, readDetail } from "@/lib/content/messages";
import { buildStructureUpdate, toStructureDraft } from "@/lib/content/structures";
import type { KnowledgeItemResponse, StructureResponse } from "@/lib/content/api";

function item(overrides: Partial<KnowledgeItemResponse> = {}): KnowledgeItemResponse {
  return {
    id: "k1",
    type: "solution",
    title: "Salesforce implementation",
    body: "We implement Salesforce.",
    status: "approved",
    size_tags: [],
    industry_tags: [],
    embedding_status: "embedded",
    embedding_error_class: null,
    created_by: null,
    approved_by: null,
    approved_at: null,
    retired_at: null,
    created_at: "2026-11-29T10:00:00Z",
    updated_at: "2026-11-29T10:00:00Z",
    ...overrides,
  };
}

function structure(): StructureResponse {
  return {
    id: "s1",
    step: "first_email",
    name: "First email",
    min_words: 80,
    max_words: 120,
    created_at: "2026-11-29T10:00:00Z",
    updated_at: "2026-11-29T10:00:00Z",
    sections: [
      { name: "subject", position: 1, kind: "ai", content: "Write a subject.", max_chars: 60, is_optional: false },
      { name: "greeting", position: 2, kind: "fixed", content: "Hi {first_name},", max_chars: null, is_optional: false },
      { name: "proof_point", position: 3, kind: "ai", content: "Optional proof.", max_chars: null, is_optional: true },
    ],
  };
}

describe("banned words", () => {
  it("splits on lines and commas, trims, drops blanks and repeats ignoring case", () => {
    expect(parseBannedWords(" guarantee \n100%,\n\nGuarantee, risk free ")).toEqual([
      "guarantee",
      "100%",
      "risk free",
    ]);
  });

  it("shows one entry per line", () => {
    expect(formatBannedWords(["a", "b"])).toBe("a\nb");
  });
});

describe("changedFields", () => {
  it("returns only the fields whose value differs, comparing lists by value", () => {
    const original = { tone: "plain", banned_words: ["a"], name: "x" };
    const draft = { tone: "warm", banned_words: ["a"], name: "x" };
    expect(changedFields(original, draft)).toEqual({ tone: "warm" });
    expect(changedFields(original, { ...draft, banned_words: ["a", "b"] })).toEqual({
      tone: "warm",
      banned_words: ["a", "b"],
    });
  });

  it("returns an empty object when nothing changed", () => {
    expect(changedFields({ a: 1 }, { a: 1 })).toEqual({});
  });
});

describe("parseLimit", () => {
  it("reads blank as no change, whole numbers above zero as values, anything else as invalid", () => {
    expect(parseLimit("  ")).toEqual({ kind: "empty" });
    expect(parseLimit("60")).toEqual({ kind: "value", value: 60 });
    expect(parseLimit("0")).toEqual({ kind: "invalid" });
    expect(parseLimit("-3")).toEqual({ kind: "invalid" });
    expect(parseLimit("6.5")).toEqual({ kind: "invalid" });
    expect(parseLimit("abc")).toEqual({ kind: "invalid" });
  });
});

describe("formatting", () => {
  it("formats timestamps in IST and shows a dash for missing or invalid ones", () => {
    expect(formatDateTime("2026-11-29T14:02:55Z")).toBe("29 Nov 2026, 7:32 PM IST");
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime("not a date")).toBe("—");
  });

  it("turns section names into words", () => {
    expect(sectionLabel("call_to_action")).toBe("call to action");
  });

  it("shows mixed snapshot values as text", () => {
    expect(formatSnapshotValue("tone")).toBe("tone");
    expect(formatSnapshotValue(["a", "b"])).toBe("a; b");
    expect(formatSnapshotValue([])).toBe("—");
    expect(formatSnapshotValue(null)).toBe("—");
    expect(formatSnapshotValue(120)).toBe("120");
    expect(formatSnapshotValue({ name: "call_to_action", content: "Call?" })).toBe(
      "call to action: Call?",
    );
  });
});

describe("failure messages", () => {
  it("explains each status and uses the server's own text for 409 and 422", () => {
    expect(describeContentFailure(undefined)).toMatch(/Cannot reach/);
    expect(describeContentFailure(403)).toMatch(/only an admin/);
    expect(describeContentFailure(404)).toMatch(/no longer exists/);
    expect(describeContentFailure(409, { detail: "The item is retired." })).toBe("The item is retired.");
    expect(describeContentFailure(409, {})).toMatch(/does not allow/);
    expect(describeContentFailure(422, { detail: "The footer must keep the unsubscribe line." })).toBe(
      "Not saved: The footer must keep the unsubscribe line.",
    );
    expect(describeContentFailure(500)).toMatch(/Something went wrong/);
  });

  it("reads a string detail or the msg of a list of validation items", () => {
    expect(readDetail({ detail: "x" })).toBe("x");
    expect(readDetail({ detail: [{ msg: "a" }, { msg: "b" }] })).toBe("a b");
    expect(readDetail({ detail: [] })).toBeNull();
    expect(readDetail(null)).toBeNull();
  });
});

describe("knowledge helpers", () => {
  it("names the embedding state per status and includes the error class when failed", () => {
    expect(embeddingLabel(item())).toBe("Embedded");
    expect(embeddingLabel(item({ status: "draft", embedding_status: null }))).toBe("Not embedded (draft)");
    expect(embeddingLabel(item({ status: "retired" }))).toBe("Not used (retired)");
    expect(
      embeddingLabel(item({ embedding_status: "failed", embedding_error_class: "AiUnavailableError" })),
    ).toBe("Embedding failed (AiUnavailableError)");
  });

  it("explains what to do only for approved items that are not usable yet", () => {
    expect(embeddingNote(item())).toBeNull();
    expect(embeddingNote(item({ embedding_status: "pending" }))).toMatch(/Refresh/);
    expect(embeddingNote(item({ embedding_status: "failed" }))).toMatch(/edited and approved again/);
    expect(embeddingNote(item({ embedding_status: "stale" }))).toMatch(/edited and approved again/);
    expect(embeddingNote(item({ status: "draft", embedding_status: null }))).toBeNull();
  });

  it("filters by title, type, size tag and industry tag together", () => {
    const items = [
      item({ id: "a", title: "ERP migration", size_tags: ["smb"], industry_tags: ["healthcare"] }),
      item({ id: "b", title: "Health check", type: "case_study", size_tags: ["enterprise"] }),
    ];
    const ids = (filters: Partial<typeof EMPTY_KNOWLEDGE_FILTERS>) =>
      filterKnowledgeItems(items, { ...EMPTY_KNOWLEDGE_FILTERS, ...filters }).map((i) => i.id);
    expect(ids({})).toEqual(["a", "b"]);
    expect(ids({ search: " health " })).toEqual(["b"]);
    expect(ids({ type: "case_study" })).toEqual(["b"]);
    expect(ids({ size: "smb" })).toEqual(["a"]);
    expect(ids({ industry: "healthcare", size: "enterprise" })).toEqual([]);
  });

  it("lists tags in words or a dash", () => {
    expect(tagSummary(item({ size_tags: ["smb"], industry_tags: ["it_services"] }))).toBe("SMB, IT/Services");
    expect(tagSummary(item())).toBe("—");
  });
});

describe("buildStructureUpdate", () => {
  it("sends nothing when the form still holds the saved values", () => {
    const saved = structure();
    expect(buildStructureUpdate(saved, toStructureDraft(saved))).toEqual({ ok: true, body: null });
  });

  it("sends only the changed word limit, fixed text, AI limit and optional flag", () => {
    const saved = structure();
    const draft = toStructureDraft(saved);
    draft.maxWords = "110";
    draft.sections.greeting.content = "Hello {first_name},";
    draft.sections.subject.maxChars = "50";
    draft.sections.proof_point.optional = false;
    expect(buildStructureUpdate(saved, draft)).toEqual({
      ok: true,
      body: {
        max_words: 110,
        sections: [
          { name: "subject", max_chars: 50 },
          { name: "greeting", content: "Hello {first_name}," },
          { name: "proof_point", is_optional: false },
        ],
      },
    });
  });

  it("treats a blank limit as no change and a bad limit as an error", () => {
    const saved = structure();
    const blank = toStructureDraft(saved);
    blank.minWords = "";
    blank.sections.subject.maxChars = "";
    expect(buildStructureUpdate(saved, blank)).toEqual({ ok: true, body: null });

    const bad = toStructureDraft(saved);
    bad.maxWords = "abc";
    expect(buildStructureUpdate(saved, bad)).toMatchObject({ ok: false });
  });
});
