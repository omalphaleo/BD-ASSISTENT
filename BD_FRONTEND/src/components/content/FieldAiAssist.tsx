"use client";

/**
 * AI assist for ONE box: a button before Edit in the field actions, and a prompt box below it.
 *
 * Needed so an admin can ask the AI about one Voice, segment-profile or structure field and save
 * just that field, instead of using a shared bar for the whole card (T-248, T-203). It reuses
 * `useAiAssist` with a single-field list, so the same server call, context handling and Undo apply.
 * Voice and profile fields place the button before Edit; structure instructions keep their
 * dedicated label-and-assist row. The generated text lands in its own textarea and Save stores it.
 */
import type { KeyboardEvent, ReactNode } from "react";

import { useAiAssist, type AssistFieldInfo } from "@/components/content/AiAssistBar";
import type { AssistSection } from "@/lib/content/api";

type Props = Readonly<{
  section: AssistSection;
  field: AssistFieldInfo;
  /** Current text of this box, by API field name. */
  values: Readonly<Record<string, string>>;
  /** The card's other boxes (label to text), so the new text fits what is already there. */
  context: Readonly<Record<string, string>>;
  /** Puts the generated text into this field's box. */
  onApply: (text: string) => void;
  /** True while the card is not in Edit mode: the AI assist button is shown but disabled. */
  locked?: boolean;
  /** Optional label shown on the left of the button row, so the button sits at the right (T-280). */
  headerLabel?: ReactNode;
  /** The field and its AI action (when it has no dedicated header label). */
  children: (aiChanged: boolean, aiAction: ReactNode) => ReactNode;
}>;

/** One field's AI action, the field itself (children) and the prompt box below it. */
export default function FieldAiAssist({
  section,
  field,
  values,
  context,
  onApply,
  locked = false,
  headerLabel,
  children,
}: Props) {
  const ai = useAiAssist({
    section,
    fields: [field],
    values,
    context,
    apply: (generated) => {
      if (generated[field.name] !== undefined) onApply(generated[field.name]);
    },
  });

  function handleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      // Enter must not submit the surrounding form.
      event.preventDefault();
      void ai.generate();
    } else if (event.key === "Escape") {
      ai.setOpen(false);
    }
  }

  const aiAction = (
    <>
      <button
        type="button"
        className="ai-assist-button"
        aria-expanded={ai.open && !locked}
        disabled={locked}
        title={locked ? "Click Edit to use AI assist" : undefined}
        aria-label={`AI assist for ${field.label}`}
        onClick={() => ai.setOpen(!ai.open)}
      >
        ✨ AI assist
      </button>
      {ai.canUndo && (
        <button
          type="button"
          className="link-button"
          aria-label={`Undo AI changes for ${field.label}`}
          onClick={ai.undo}
        >
          Undo AI changes
        </button>
      )}
    </>
  );

  return (
    <div className="field-assist">
      {headerLabel && (
        <div className="ai-bar-top ai-bar-top-split">
          {headerLabel}
          {aiAction}
        </div>
      )}
      {children(ai.changed.has(field.name), headerLabel ? null : aiAction)}
      {ai.open && !locked && (
        <div className="ai-prompt-bar">
          <div className="ai-prompt-row">
            <input
              type="text"
              value={ai.instruction}
              placeholder="Enter keywords or instructions for this field..."
              aria-label={`Keywords or instructions for ${field.label}`}
              maxLength={500}
              autoFocus
              disabled={ai.busy}
              onChange={(event) => ai.setInstruction(event.target.value)}
              onKeyDown={handleKey}
            />
            <button
              type="button"
              className="button"
              aria-label={`Generate ${field.label}`}
              disabled={ai.busy || ai.instruction.trim() === ""}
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
          </div>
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
