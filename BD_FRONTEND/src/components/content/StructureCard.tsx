"use client";

/**
 * One email structure: its word limits and ordered sections (task M4-A5, D-084, D-112).
 *
 * Needed so everyone can see how each email in the sequence is built (which parts the app
 * inserts and which the AI writes), and so an admin can edit the values: word limits, a fixed
 * section's text, an AI section's character limit and whether it is optional. Names, order and
 * who writes a section cannot be changed here. The server checks every rule (known
 * placeholders, the footer's unsubscribe line, no limit on a fixed section) and its message is
 * shown when it refuses. The role only chooses the layout (D-113).
 */
import { useState, type FormEvent } from "react";

import Notice, { type NoticeMessage } from "@/components/content/Notice";
import RestoreDefaultButton from "@/components/content/RestoreDefaultButton";
import VersionHistory from "@/components/content/VersionHistory";
import {
  getStructureVersionsContentStructuresStepVersionsGet,
  restoreStructureDefaultContentStructuresStepRestoreDefaultPost,
  updateStructureContentStructuresStepPatch,
  type StructureResponse,
} from "@/lib/content/api";
import { KIND_LABELS, sectionLabel } from "@/lib/content/config";
import { describeContentFailure } from "@/lib/content/messages";
import {
  buildStructureUpdate,
  toStructureDraft,
  type SectionDraft,
  type StructureDraft,
} from "@/lib/content/structures";
import type { LoadResult } from "@/lib/content/useLoad";

/** Renders one structure; admins get the editable values, everyone else the same facts as text. */
export default function StructureCard({
  structure,
  isAdmin,
}: Readonly<{ structure: StructureResponse; isAdmin: boolean }>) {
  // The last saved structure: the starting point for "what changed", updated after each save.
  const [saved, setSaved] = useState<StructureResponse>(structure);
  const [draft, setDraft] = useState<StructureDraft>(toStructureDraft(structure));
  const [notice, setNotice] = useState<NoticeMessage | null>(null);
  const [busy, setBusy] = useState(false);
  const [historyKey, setHistoryKey] = useState(0);

  const plan = buildStructureUpdate(saved, draft);
  const hasChanges = !plan.ok || plan.body !== null;

  function setSection(name: string, change: Partial<SectionDraft>) {
    setDraft({ ...draft, sections: { ...draft.sections, [name]: { ...draft.sections[name], ...change } } });
  }

  async function run(call: Promise<LoadResult<StructureResponse>>, success: string) {
    setBusy(true);
    setNotice(null);
    const result = await call;
    setBusy(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeContentFailure(result.response?.status, result.error) });
      return;
    }
    setSaved(result.data);
    setDraft(toStructureDraft(result.data));
    setNotice({ kind: "success", text: success });
    setHistoryKey((key) => key + 1);
  }

  function handleSave(event: FormEvent) {
    event.preventDefault();
    if (!plan.ok) {
      setNotice({ kind: "error", text: plan.message });
      return;
    }
    if (plan.body === null) return;
    void run(
      updateStructureContentStructuresStepPatch({ path: { step: saved.step }, body: plan.body }),
      `${saved.name} saved.`,
    );
  }

  const stepPath = { step: saved.step };
  return (
    <article className="card">
      <h2>{saved.name}</h2>
      <form onSubmit={handleSave} aria-label={`Edit ${saved.name}`}>
        {isAdmin ? (
          <div className="toolbar">
            <label className="field">
              <span>Minimum words (blank: no change)</span>
              <input
                type="text"
                inputMode="numeric"
                value={draft.minWords}
                onChange={(event) => setDraft({ ...draft, minWords: event.target.value })}
              />
            </label>
            <label className="field">
              <span>Maximum words</span>
              <input
                type="text"
                inputMode="numeric"
                value={draft.maxWords}
                onChange={(event) => setDraft({ ...draft, maxWords: event.target.value })}
              />
            </label>
          </div>
        ) : (
          <p>
            Length:{" "}
            {saved.min_words === null
              ? `${saved.max_words} words or fewer`
              : `${saved.min_words} to ${saved.max_words} words`}
            .
          </p>
        )}

        <ol className="section-list">
          {saved.sections.map((section) => (
            <li key={section.name}>
              <strong>{sectionLabel(section.name)}</strong> — {KIND_LABELS[section.kind]}
              {section.is_optional ? ", optional" : ""}
              {section.kind === "ai" && (
                <p className="field-hint">
                  Instruction to the AI: {section.content || "—"}
                  {section.max_chars !== null ? ` (up to ${section.max_chars} characters)` : ""}
                </p>
              )}
              {section.kind === "fixed" && !isAdmin && (
                <pre className="fixed-text">{section.content || "—"}</pre>
              )}
              {isAdmin && section.kind === "fixed" && (
                <label className="field">
                  <span>{`Text of ${sectionLabel(section.name)}`}</span>
                  <textarea
                    rows={section.content.includes("\n") ? 4 : 2}
                    value={draft.sections[section.name].content}
                    onChange={(event) => setSection(section.name, { content: event.target.value })}
                  />
                </label>
              )}
              {isAdmin && section.kind === "ai" && (
                <div className="toolbar">
                  <label className="field">
                    <span>{`Character limit of ${sectionLabel(section.name)} (blank: no change)`}</span>
                    <input
                      type="text"
                      inputMode="numeric"
                      value={draft.sections[section.name].maxChars}
                      onChange={(event) => setSection(section.name, { maxChars: event.target.value })}
                    />
                  </label>
                  <label className="field">
                    <span>{`${sectionLabel(section.name)} is optional`}</span>
                    <input
                      type="checkbox"
                      checked={draft.sections[section.name].optional}
                      onChange={(event) => setSection(section.name, { optional: event.target.checked })}
                    />
                  </label>
                </div>
              )}
            </li>
          ))}
        </ol>

        {isAdmin && (
          <>
            <Notice message={notice} />
            <div className="row-actions">
              <button className="button" type="submit" disabled={busy || !hasChanges}>
                Save {saved.name}
              </button>
              <RestoreDefaultButton
                label={`Restore default for ${saved.name}`}
                busy={busy}
                onConfirm={() =>
                  void run(
                    restoreStructureDefaultContentStructuresStepRestoreDefaultPost({ path: stepPath }),
                    `${saved.name} restored to the default.`,
                  )
                }
              />
            </div>
          </>
        )}
      </form>
      <VersionHistory
        load={() => getStructureVersionsContentStructuresStepVersionsGet({ path: stepPath })}
        refreshKey={String(historyKey)}
      />
    </article>
  );
}
