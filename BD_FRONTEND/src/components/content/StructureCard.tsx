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

import FieldAiAssist from "@/components/content/FieldAiAssist";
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
import { FIXED_TEXT_PLACEHOLDERS, KIND_LABELS, sectionLabel } from "@/lib/content/config";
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

/**
 * The "Instruction to the AI" box of one AI-written section. It follows the card's Edit mode;
 * while editing, the Voice-style "✨ AI assist" bar can draft or refine the text (T-277).
 */
function InstructionField({
  structureName,
  sectionName,
  value,
  editing,
  onChange,
}: Readonly<{
  structureName: string;
  sectionName: string;
  value: string;
  editing: boolean;
  onChange: (value: string) => void;
}>) {
  const label = `Instruction to the AI for ${sectionLabel(sectionName)}`;
  const textareaId = useId();
  // The label sits left of the AI assist button; the textarea below is linked to it by id.
  const box = (aiChanged: boolean) => (
    <div className={`field section-textarea${aiChanged ? " field-ai-changed" : ""}`}>
      <textarea
        id={textareaId}
        rows={3}
        readOnly={!editing}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
  // The assist button is always visible but disabled until Edit: nothing can be generated into a locked box.
  return (
    <FieldAiAssist
      locked={!editing}
      headerLabel={
        <label className="section-field-label" htmlFor={textareaId}>
          {label}
        </label>
      }
      section="structure_instruction"
      field={{ name: "instruction", label }}
      values={{ instruction: value }}
      context={{ Email: structureName, Section: sectionLabel(sectionName) }}
      onApply={onChange}
    >
      {box}
    </FieldAiAssist>
  );
}

/** A small chevron icon: points down when closed and turns up when open (decorative). */
function Chevron({ open }: Readonly<{ open: boolean }>) {
  return (
    <svg
      className={open ? "chevron-icon chevron-icon-open" : "chevron-icon"}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 6l4 4 4-4" />
    </svg>
  );
}

/**
 * The clickable summary row of one section: name, type badge, one-line preview, length pill and
 * chevron. The toggle is this button alone; the section's inputs live outside it, so clicking
 * them never collapses the row. The preview and pill show the draft, so unsaved edits are visible.
 */
function SectionHeader({
  section,
  draft,
  isAdmin,
  open,
  bodyId,
  onToggle,
}: Readonly<{
  section: StructureResponse["sections"][number];
  draft: SectionDraft;
  isAdmin: boolean;
  open: boolean;
  bodyId: string;
  onToggle: () => void;
}>) {
  const text = isAdmin ? draft.content : section.content;
  const limit = isAdmin ? draft.maxChars.trim() : String(section.max_chars ?? "");
  const optional = isAdmin ? draft.optional : section.is_optional;
  const edited =
    isAdmin &&
    (draft.content !== section.content ||
      draft.maxChars !== String(section.max_chars ?? "") ||
      draft.optional !== section.is_optional);
  return (
    <button
      type="button"
      className="section-header"
      aria-expanded={open}
      aria-controls={bodyId}
      onClick={onToggle}
    >
      <span className="section-head">
        <strong>{sectionLabel(section.name)}</strong>
        <span className={section.kind === "ai" ? "badge badge-ok" : "badge"}>
          {KIND_LABELS[section.kind]}
        </span>
        {edited && <span className="badge badge-edited">edited</span>}
      </span>
      <span className="section-preview">{text.replace(/\s+/g, " ").trim() || "—"}</span>
      <span className="section-meta">
        {optional && <span className="badge">optional</span>}
        {section.kind === "ai" && (
          <span className="badge">{limit === "" ? "No limit" : `${limit} chars`}</span>
        )}
        <span className="section-chevron" aria-hidden="true">
          <Chevron open={open} />
        </span>
      </span>
    </button>
  );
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
  // An admin can always type; Save lights up only when something changed (no Edit button).
  const editing = isAdmin;
  // Which section rows are expanded; all start collapsed for a one-screen overview (T-279).
  const [openSections, setOpenSections] = useState<Record<string, boolean>>({});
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
    setNotice({ kind: "success", text: success });
    setHistoryKey((key) => key + 1);
  }

  /** Discard: throws away unsaved edits and restores the last saved values. */
  function cancelEdit() {
    setDraft(toStructureDraft(saved));
    setNotice(null);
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
            <span className="accordion-toggle">
              {open ? "Close" : isAdmin ? "Configure" : "View"}
              <Chevron open={open} />
            </span>
          </span>
        </button>
      </h2>

      {open && (
        <div className="accordion-body" id={bodyId}>
          <form className="structure-form" onSubmit={handleSave} aria-label={`Edit ${saved.name}`}>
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
                  <SectionHeader
                    section={section}
                    draft={draft.sections[section.name]}
                    isAdmin={isAdmin}
                    open={Boolean(openSections[section.name])}
                    bodyId={`${bodyId}-${section.name}`}
                    onToggle={() =>
                      setOpenSections({
                        ...openSections,
                        [section.name]: !openSections[section.name],
                      })
                    }
                  />
                  {openSections[section.name] && (
                  <div className="section-body" id={`${bodyId}-${section.name}`}>
                  {section.kind === "ai" && !isAdmin && (
                    <p className="field-hint">
                      Instruction to the AI: {section.content || "—"}
                      {section.max_chars !== null ? ` (up to ${section.max_chars} characters)` : ""}
                    </p>
                  )}
                  {isAdmin && section.kind === "ai" && (
                    <InstructionField
                      structureName={saved.name}
                      sectionName={section.name}
                      value={draft.sections[section.name].content}
                      editing={editing}
                      onChange={(content) => setSection(section.name, { content })}
                    />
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
                  {isAdmin && section.kind === "fixed" && (
                    <div className="field-hint placeholder-help">
                      <p>Placeholders you can use in this text:</p>
                      <ul>
                        {FIXED_TEXT_PLACEHOLDERS.map((placeholder) => (
                          <li key={placeholder.token}>
                            <code>{placeholder.token}</code>: {placeholder.meaning}
                          </li>
                        ))}
                      </ul>
                      <p>A line whose placeholder has no value is left out of the email.</p>
                    </div>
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
                  </div>
                  )}
                </li>
              ))}
            </ol>

            <Notice message={isAdmin ? notice : null} />
            {/* Footer row: Restore on the left, then Edit and Save, history on the right (T-279). */}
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
                  {/* Save stores every changed value of this structure at once; it is enabled only when something changed. */}
                  <div className="editable-field-actions">
                    {hasChanges && (
                      <button
                        type="button"
                        className="button button-secondary button-small"
                        aria-label={`Discard changes to ${saved.name}`}
                        disabled={busy}
                        onClick={cancelEdit}
                      >
                        Discard
                      </button>
                    )}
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
