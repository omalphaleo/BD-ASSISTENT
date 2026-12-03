"use client";

/**
 * One AI assist bar per card (voice or segment profile): describe, tick the fields, generate, undo.
 *
 * Needed so the admin asks for several boxes in one go ("friendly, no jargon") and gets cohesive
 * text from a single AI call, instead of a button on every box. `useAiAssist` holds the state so
 * The card marks targets before generation and keeps actually changed boxes highlighted afterward.
 * Only the ticked fields are sent and changed; everything else is untouched. Nothing is saved here:
 * the card's own Save still sends the text through the server's rules. Used in admin forms only;
 * the server refuses anyone who is not an admin.
 */
import { useState, type KeyboardEvent } from "react";

import { aiAssistSectionContentAiAssistSectionPost, type AssistSection } from "@/lib/content/api";
import { describeContentFailure } from "@/lib/content/messages";

/** One box the bar can target: the API field name and its label. */
export type AssistFieldInfo = Readonly<{ name: string; label: string }>;

const PLACEHOLDER =
  "Describe what you want to generate or update across the selected fields...";
// The server refuses a longer context value, so untouched boxes are cut to this.
const MAX_CONTEXT_VALUE_LENGTH = 1500;

/** CSS class that tints a box the AI will update (empty when it is not a target). */
export function aiTargetClass(ai: AiAssistState, name: string): string {
  return ai.open && ai.selected.has(name) ? "field-ai-target" : "";
}

/** CSS class that keeps a box highlighted after its value actually changed through AI. */
export function aiChangedClass(ai: AiAssistState, name: string): string {
  return ai.changed.has(name) ? "field-ai-changed" : "";
}

export type AiAssistState = {
  open: boolean;
  selected: ReadonlySet<string>;
  changed: ReadonlySet<string>;
};

type Args = Readonly<{
  section: AssistSection;
  fields: readonly AssistFieldInfo[];
  /** Current text of every box, by API field name. */
  values: Readonly<Record<string, string>>;
  /** Puts new text into boxes (by API field name); other boxes must stay as they are. */
  apply: (values: Readonly<Record<string, string>>) => void;
  /** Extra background for the AI, such as the segment name. */
  context?: Readonly<Record<string, string>>;
}>;

/** State and actions of one bar, including which boxes the latest AI run changed. */
export function useAiAssist({ section, fields, values, apply, context = {} }: Args) {
  const [open, setOpen] = useState(false);
  // Nothing is ticked at first (and again after each generation); Generate stays disabled
  // until at least one box is ticked.
  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set());
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [changed, setChanged] = useState<ReadonlySet<string>>(() => new Set());
  // The texts before the last AI change, only for the boxes it changed; null when nothing to undo.
  const [previous, setPrevious] = useState<Record<string, string> | null>(null);

  // A bar with one box (the per-field assist, T-248) always targets it; no ticking needed.
  const isTarget = (name: string) => fields.length === 1 || selected.has(name);
  const targets = fields.map((field) => field.name).filter(isTarget);

  function toggle(name: string) {
    const next = new Set(selected);
    if (next.has(name)) next.delete(name);
    else next.add(name);
    setSelected(next);
  }

  function toggleAll() {
    setSelected(selected.size === fields.length ? new Set() : new Set(fields.map((f) => f.name)));
  }

  async function generate() {
    const wish = instruction.trim();
    if (wish === "" || targets.length === 0 || busy) return;
    setBusy(true);
    setError(null);
    // Boxes that stay untouched go along as context, so the new text fits what is already there.
    const fullContext: Record<string, string> = { ...context };
    for (const field of fields) {
      const text = (values[field.name] ?? "").trim();
      if (!isTarget(field.name) && text !== "") {
        fullContext[field.label] = text.slice(0, MAX_CONTEXT_VALUE_LENGTH);
      }
    }
    const result = await aiAssistSectionContentAiAssistSectionPost({
      body: {
        section,
        instruction: wish,
        target_fields: targets,
        current_values: Object.fromEntries(targets.map((name) => [name, values[name] ?? ""])),
        context: fullContext,
      },
    });
    setBusy(false);
    if (!result.data) {
      setError(describeContentFailure(result.response?.status, result.error));
      return;
    }
    const generated = result.data.generated_values;
    const changedNames = Object.keys(generated).filter(
      (name) => (values[name] ?? "") !== generated[name],
    );
    setPrevious(
      changedNames.length > 0
        ? Object.fromEntries(changedNames.map((name) => [name, values[name] ?? ""]))
        : null,
    );
    setChanged(new Set(changedNames));
    apply(generated);
    setInstruction("");
    // Every box starts unticked again, so the next generation needs a fresh choice.
    setSelected(new Set());
  }

  function undo() {
    if (previous === null) return;
    apply(previous);
    setPrevious(null);
    setChanged(new Set());
  }

  return {
    open,
    selected,
    changed,
    instruction,
    busy,
    error,
    canUndo: previous !== null,
    fields,
    targetCount: targets.length,
    setOpen: (value: boolean) => {
      setOpen(value);
      setError(null);
    },
    setInstruction,
    toggle,
    toggleAll,
    generate,
    undo,
  };
}

/** The collapsible bar: a "✨ AI assist" toggle, then prompt row, field pills and undo. */
export default function AiAssistBar({ ai }: Readonly<{ ai: ReturnType<typeof useAiAssist> }>) {
  const allSelected = ai.selected.size === ai.fields.length;
  function handleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      // Enter must not submit the surrounding Save form.
      event.preventDefault();
      void ai.generate();
    } else if (event.key === "Escape") {
      ai.setOpen(false);
    }
  }

  return (
    <div className="ai-bar">
      <div className="ai-bar-top">
        <button
          type="button"
          className="ai-assist-button"
          aria-expanded={ai.open}
          onClick={() => ai.setOpen(!ai.open)}
        >
          ✨ AI assist
        </button>
        {ai.canUndo && (
          <button type="button" className="link-button" onClick={ai.undo}>
            Undo AI changes
          </button>
        )}
      </div>
      {ai.open && (
        <div className="ai-prompt-bar">
          <div className="ai-prompt-row">
            <input
              type="text"
              value={ai.instruction}
              placeholder={PLACEHOLDER}
              aria-label="Tell AI what to generate or update"
              maxLength={500}
              autoFocus
              disabled={ai.busy}
              onChange={(event) => ai.setInstruction(event.target.value)}
              onKeyDown={handleKey}
            />
            <button
              type="button"
              className="button"
              disabled={ai.busy || ai.instruction.trim() === "" || ai.targetCount === 0}
              onClick={() => void ai.generate()}
            >
              {ai.busy ? (
                <>
                  <span className="spinner" aria-hidden="true" /> Generating...
                </>
              ) : (
                "Generate"
              )}
            </button>
            <button
              type="button"
              className="button button-secondary"
              aria-label="Close AI assist"
              disabled={ai.busy}
              onClick={() => ai.setOpen(false)}
            >
              ×
            </button>
          </div>
          <fieldset className="ai-fields" disabled={ai.busy}>
            <legend>Fields to update</legend>
            {ai.fields.map((field) => (
              <label
                key={field.name}
                className={`ai-pill${ai.selected.has(field.name) ? " ai-pill-on" : ""}`}
              >
                <input
                  type="checkbox"
                  checked={ai.selected.has(field.name)}
                  onChange={() => ai.toggle(field.name)}
                />
                {field.label}
              </label>
            ))}
            <button type="button" className="link-button" onClick={ai.toggleAll}>
              {allSelected ? "Select none" : "Select all"}
            </button>
          </fieldset>
          {ai.error && (
            <p className="ai-prompt-error" role="alert">
              {ai.error}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
