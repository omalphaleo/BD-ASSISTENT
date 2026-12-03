"use client";

/**
 * One email structure as a collapsible card: its word limits and ordered sections
 * (task M4-A5, T-179; D-084, D-112).
 *
 * Needed so everyone can see how each email in the sequence is built (which parts the app
 * inserts and which the AI writes), and so an admin can edit the values: word limits, a fixed
 * section's text, an AI section's character limit and whether it is optional. Names, order and
 * who writes a section cannot be changed here. The card starts closed and its header already
 * shows the flow of sections, the word limit and the number of optional sections, so the whole
 * sequence fits on one screen. The server checks every rule (known placeholders, the footer's
 * unsubscribe line, no limit on a fixed section) and its message is shown when it refuses. The
 * role only chooses the layout (D-113).
 */
import { useId, useState, type FormEvent } from "react";

import Notice, { type NoticeMessage } from "@/components/content/Notice";
import RestoreDefaultButton from "@/components/content/RestoreDefaultButton";
import VersionHistory from "@/components/content/VersionHistory";
import {
  getStructureVersionsContentStructuresStepVersionsGet,
  restoreStructureDefaultContentStructuresStepRestoreDefaultPost,
  restoreStructureVersionContentStructuresStepVersionsVersionNumberRestorePost,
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

/** "80–120 words" or "Max 70 words" (no minimum) for the header badge. */
function wordLimitText(structure: StructureResponse): string {
  return structure.min_words === null
    ? `Max ${structure.max_words} words`
    : `${structure.min_words}–${structure.max_words} words`;
}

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
  const [open, setOpen] = useState(false);
  // Values are locked until the admin clicks Edit (T-252).
  const [editing, setEditing] = useState(false);
  const bodyId = useId();

  const plan = buildStructureUpdate(saved, draft);
  const hasChanges = !plan.ok || plan.body !== null;
  const optionalCount = saved.sections.filter((section) => section.is_optional).length;

  function setSection(name: string, change: Partial<SectionDraft>) {
    setDraft({
      ...draft,
      sections: { ...draft.sections, [name]: { ...draft.sections[name], ...change } },
    });
  }

  async function run(call: Promise<LoadResult<StructureResponse>>, success: string) {
    setBusy(true);
    setNotice(null);
    const result = await call;
    setBusy(false);
    if (!result.data) {
      setNotice({
        kind: "error",
        text: describeContentFailure(result.response?.status, result.error),
      });
      return;
    }
    setSaved(result.data);
    setDraft(toStructureDraft(result.data));
    setEditing(false);
    setNotice({ kind: "success", text: success });
    setHistoryKey((key) => key + 1);
  }

  /** Cancel: throws away unsaved edits and locks the values again. */
  function cancelEdit() {
    setDraft(toStructureDraft(saved));
    setNotice(null);
    setEditing(false);
  }

  function handleSave(event?: FormEvent) {
    event?.preventDefault();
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
  const history = (
    <VersionHistory
      load={() => getStructureVersionsContentStructuresStepVersionsGet({ path: stepPath })}
      refreshKey={String(historyKey)}
      inline
      busy={busy}
      // Only an admin can restore; everyone else gets the read-only list.
      onRestore={
        isAdmin
          ? (versionNumber) =>
              void run(
                restoreStructureVersionContentStructuresStepVersionsVersionNumberRestorePost({
                  path: { ...stepPath, version_number: versionNumber },
                }),
                `${saved.name} restored to v${versionNumber}.`,
              )
          : undefined
      }
    />
  );

  return (
    <article className="accordion">
      {/* The whole header is the toggle; it shows the summary while the card is closed. */}
      <h2 className="accordion-heading">
        <button
          type="button"
          className="accordion-header"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
        >
          <span className="accordion-title">
            <span className="accordion-name">{saved.name}</span>
            <span className="muted">
              {saved.sections.length} sections:{" "}
              {saved.sections.map((section) => sectionLabel(section.name)).join(" · ")}
            </span>
          </span>
          <span className="accordion-meta">
            <span className="badge">{wordLimitText(saved)}</span>
            {optionalCount > 0 && <span className="badge">{optionalCount} optional</span>}
            <span className="accordion-toggle">{open ? "Close ▴" : isAdmin ? "Configure ▾" : "View ▾"}</span>
          </span>
        </button>
      </h2>

      {open && (
        <div className="accordion-body" id={bodyId}>
          <form onSubmit={handleSave} aria-label={`Edit ${saved.name}`}>
            {isAdmin && (
              // Edit unlocks the values; Save stores every changed value of this structure at once.
              <div className="editable-field-actions card-edit-bar">
                <button
                  type="button"
                  className="button button-secondary button-small"
                  aria-label={`${editing ? "Cancel editing" : "Edit"} ${saved.name}`}
                  disabled={busy}
                  onClick={() => (editing ? cancelEdit() : setEditing(true))}
                >
                  {editing ? "Cancel" : "Edit"}
                </button>
                <button
                  type="button"
                  className="button button-small"
                  aria-label={`Save ${saved.name}`}
                  disabled={busy || !hasChanges}
                  onClick={() => handleSave()}
                >
                  Save
                </button>
              </div>
            )}
            {isAdmin ? (
              <div className="word-limits">
                <label className="field">
                  <span>Minimum words</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    placeholder="No change"
                    readOnly={!editing}
                    value={draft.minWords}
                    onChange={(event) => setDraft({ ...draft, minWords: event.target.value })}
                  />
                </label>
                <label className="field">
                  <span>Maximum words</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    readOnly={!editing}
                    value={draft.maxWords}
                    onChange={(event) => setDraft({ ...draft, maxWords: event.target.value })}
                  />
                </label>
              </div>
            ) : (
              <p className="word-limits-text">
                Length:{" "}
                {saved.min_words === null
                  ? `${saved.max_words} words or fewer`
                  : `${saved.min_words} to ${saved.max_words} words`}
                .
              </p>
            )}

            <ol className="section-list">
              {saved.sections.map((section) => (
                <li key={section.name} className="section-card">
                  <div className="section-head">
                    <strong>{sectionLabel(section.name)}</strong>
                    <span className={section.kind === "ai" ? "badge badge-ok" : "badge"}>
                      {KIND_LABELS[section.kind]}
                    </span>
                    {section.is_optional && <span className="badge">optional</span>}
                  </div>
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
                    <label className="field section-textarea">
                      <span>{`Text of ${sectionLabel(section.name)}`}</span>
                      <textarea
                        rows={section.content.includes("\n") ? 4 : 2}
                        readOnly={!editing}
                        value={draft.sections[section.name].content}
                        onChange={(event) =>
                          setSection(section.name, { content: event.target.value })
                        }
                      />
                    </label>
                  )}
                  {isAdmin && section.kind === "ai" && (
                    <div className="section-controls">
                      <label className="field">
                        <span>{`Character limit of ${sectionLabel(section.name)} (blank: no change)`}</span>
                        <input
                          type="text"
                          inputMode="numeric"
                          readOnly={!editing}
                          value={draft.sections[section.name].maxChars}
                          onChange={(event) =>
                            setSection(section.name, { maxChars: event.target.value })
                          }
                        />
                      </label>
                      <label className="check-field">
                        <input
                          type="checkbox"
                          disabled={!editing}
                          checked={draft.sections[section.name].optional}
                          onChange={(event) =>
                            setSection(section.name, { optional: event.target.checked })
                          }
                        />
                        <span>{`${sectionLabel(section.name)} is optional`}</span>
                      </label>
                    </div>
                  )}
                </li>
              ))}
            </ol>

            <Notice message={isAdmin ? notice : null} />
            {/* Footer row: Restore on the left, history on the right. Edit and Save sit at the top. */}
            <div className="card-footer">
              {isAdmin && (
                <>
                  <RestoreDefaultButton
                    label={`Restore default for ${saved.name}`}
                    busy={busy}
                    onConfirm={() =>
                      void run(
                        restoreStructureDefaultContentStructuresStepRestoreDefaultPost({
                          path: stepPath,
                        }),
                        `${saved.name} restored to the default.`,
                      )
                    }
                  />
                </>
              )}
              {history}
            </div>
          </form>
        </div>
      )}
    </article>
  );
}
