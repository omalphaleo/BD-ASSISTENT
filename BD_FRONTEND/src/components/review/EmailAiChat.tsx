"use client";

/**
 * Per-email, per-field scoped AI assistant embedded inside an active EmailCard.
 *
 * Needed so a rep can refine one email (or a single field like Subject or Opening) through
 * conversational prompts without regenerating the whole sequence or leaking context across emails.
 * Chat state (`EmailChatState`) is keyed by step in SequenceReview, keeping each email isolated.
 */
import { type KeyboardEvent, useRef } from "react";

import {
  assistEmailSequencesSequenceIdEmailsStepAiAssistPost,
  type EmailAiAssistRequest,
  type EmailAiAssistResponse,
} from "@/lib/review/api";
import { describeEmailAiFailure, sectionLabel } from "@/lib/review/review";
import Button from "@/components/ui/Button";

export type EmailChatMessage = Readonly<{
  id: string;
  role: "user" | "assistant";
  content: string;
  updatedFields?: readonly string[];
}>;

export type EmailChatState = Readonly<{
  /** "all" targets every AI-editable field of this email; a field name targets only that field. */
  targetField: string;
  prompt: string;
  busy: boolean;
  error: string | null;
  messages: readonly EmailChatMessage[];
  /** Previous values of fields overwritten by the most recent AI edit on this email. */
  undoSnapshot: Readonly<Record<string, string>> | null;
}>;

/** What an AI-assist call answers: the suggestions, or the failure's error and HTTP status. */
export type AssistOutcome = Readonly<{
  data?: EmailAiAssistResponse;
  error?: unknown;
  response?: Readonly<{ status: number }>;
}>;

/**
 * Sends one AI-assist request for this email. The review screen leaves it out (the sequence
 * endpoint is the default); the campaign monitor passes its own, which goes to the held message.
 */
export type AssistCall = (body: EmailAiAssistRequest) => Promise<AssistOutcome>;

export function createInitialEmailChatState(): EmailChatState {
  return {
    targetField: "all",
    prompt: "",
    busy: false,
    error: null,
    messages: [],
    undoSnapshot: null,
  };
}

const QUICK_PROMPTS: readonly Readonly<{
  label: string;
  prompt: string;
  subjectOnly?: boolean;
}>[] = [
  {
    label: "Shorter",
    prompt: "Make this more concise while keeping the core message.",
  },
  {
    label: "Warmer tone",
    prompt: "Make the tone warmer and more conversational.",
  },
  {
    label: "Clearer hook",
    prompt: "Make the opening hook sharper and more relevant.",
  },
  {
    label: "Sharper subject",
    prompt: "Write a shorter, more compelling subject line.",
    subjectOnly: true,
  },
];

export default function EmailAiChat({
  sequenceId,
  step,
  stepTitle,
  sectionNames,
  currentSections,
  chatState,
  disabled,
  onUpdateChat,
  onApplySections,
  onUndoSections,
  assist,
}: Readonly<{
  /** Needed only by the default (review screen) call; the monitor passes `assist` instead. */
  sequenceId?: string;
  assist?: AssistCall;
  step: number;
  stepTitle: string;
  sectionNames: readonly string[];
  currentSections: Readonly<Record<string, string>>;
  chatState: EmailChatState;
  disabled: boolean;
  onUpdateChat: (updater: (prev: EmailChatState) => EmailChatState) => void;
  onApplySections: (suggested: Readonly<Record<string, string>>) => void;
  onUndoSections: (previous: Readonly<Record<string, string>>) => void;
}>) {
  const nextId = useRef(0);
  const activeScope =
    chatState.targetField !== "all" &&
    sectionNames.includes(chatState.targetField)
      ? chatState.targetField
      : "all";
  const targetFields =
    activeScope === "all" ? [...sectionNames] : [activeScope];
  const scopeSummary =
    activeScope === "all"
      ? `${stepTitle} · All fields`
      : `${stepTitle} · ${sectionLabel(activeScope)}`;

  async function submitPrompt(overridePrompt?: string) {
    const instruction = (overridePrompt ?? chatState.prompt).trim();
    if (!instruction || chatState.busy || disabled || targetFields.length === 0)
      return;

    const historyPayload = chatState.messages.slice(-10).map((turn) => ({
      role: turn.role,
      content: turn.content,
    }));

    const scopedSections = Object.fromEntries(
      sectionNames.map((name) => [name, currentSections[name] ?? ""]),
    );

    const userMsgId = `u-${step}-${++nextId.current}`;
    onUpdateChat((prev) => ({
      ...prev,
      prompt: overridePrompt ? prev.prompt : "",
      busy: true,
      error: null,
      messages: [
        ...prev.messages,
        { id: userMsgId, role: "user", content: instruction },
      ],
    }));

    try {
      const request: EmailAiAssistRequest = {
        instruction,
        target_fields: targetFields,
        current_sections: scopedSections,
        history: historyPayload,
      };
      const result: AssistOutcome = assist
        ? await assist(request)
        : await assistEmailSequencesSequenceIdEmailsStepAiAssistPost({
            path: { sequence_id: sequenceId ?? "", step },
            body: request,
          });

      if (!result.data) {
        onUpdateChat((prev) => ({
          ...prev,
          busy: false,
          error: describeEmailAiFailure(result.response?.status, result.error),
        }));
        return;
      }

      const { reply, suggested_sections: suggested } = result.data;
      const updatedNames = Object.keys(suggested);
      const snapshot = Object.fromEntries(
        updatedNames.map((name) => [name, currentSections[name] ?? ""]),
      );
      onApplySections(suggested);

      const assistantMsgId = `a-${step}-${++nextId.current}`;
      onUpdateChat((prev) => ({
        ...prev,
        busy: false,
        error: null,
        undoSnapshot: updatedNames.length > 0 ? snapshot : prev.undoSnapshot,
        messages: [
          ...prev.messages,
          {
            id: assistantMsgId,
            role: "assistant",
            content: reply,
            updatedFields: updatedNames,
          },
        ],
      }));
    } catch {
      onUpdateChat((prev) => ({
        ...prev,
        busy: false,
        error: describeEmailAiFailure(undefined),
      }));
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") {
      event.preventDefault();
      void submitPrompt();
    }
  }

  function handleUndo() {
    if (!chatState.undoSnapshot) return;
    onUndoSections(chatState.undoSnapshot);
    onUpdateChat((prev) => ({ ...prev, undoSnapshot: null, error: null }));
  }

  const hasSubject = sectionNames.includes("subject");
  const chips = QUICK_PROMPTS.filter((chip) => !chip.subjectOnly || hasSubject);

  return (
    <aside
      className="review-ai-panel"
      aria-label={`AI assistant for ${stepTitle}`}
    >
      <div className="review-ai-header">
        <div>
          <h4 className="review-ai-title">✨ AI assistant</h4>
          <p className="review-ai-scope">Scoped to {scopeSummary}</p>
        </div>
        {chatState.undoSnapshot && (
          <button
            type="button"
            className="link-button"
            disabled={chatState.busy || disabled}
            onClick={handleUndo}
          >
            Undo AI edit
          </button>
        )}
      </div>

      <div
        className="review-ai-targets"
        role="group"
        aria-label={`Target field for ${stepTitle}`}
      >
        <button
          type="button"
          className={`ai-pill${activeScope === "all" ? " ai-pill-on" : ""}`}
          aria-pressed={activeScope === "all"}
          disabled={chatState.busy || disabled}
          onClick={() =>
            onUpdateChat((prev) => ({ ...prev, targetField: "all" }))
          }
        >
          All fields
        </button>
        {sectionNames.map((name) => (
          <button
            key={name}
            type="button"
            className={`ai-pill${activeScope === name ? " ai-pill-on" : ""}`}
            aria-pressed={activeScope === name}
            disabled={chatState.busy || disabled}
            onClick={() =>
              onUpdateChat((prev) => ({ ...prev, targetField: name }))
            }
          >
            {sectionLabel(name)}
          </button>
        ))}
      </div>

      <div className="review-ai-quick">
        {chips.map((chip) => (
          <button
            key={chip.label}
            type="button"
            className="review-ai-chip"
            disabled={chatState.busy || disabled}
            onClick={() => {
              if (chip.subjectOnly && hasSubject) {
                onUpdateChat((prev) => ({ ...prev, targetField: "subject" }));
              }
              void submitPrompt(chip.prompt);
            }}
          >
            {chip.label}
          </button>
        ))}
      </div>

      {chatState.messages.length > 0 && (
        <div className="review-ai-thread" aria-live="polite">
          {chatState.messages.map((msg) => (
            <div
              key={msg.id}
              className={`review-ai-msg review-ai-msg-${msg.role}`}
            >
              <span className="review-ai-msg-role">
                {msg.role === "user" ? "You" : "Assistant"}
              </span>
              <p className="review-ai-msg-text">{msg.content}</p>
              {msg.updatedFields && msg.updatedFields.length > 0 && (
                <p className="review-ai-msg-applied">
                  Applied to: {msg.updatedFields.map(sectionLabel).join(", ")}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {chatState.error && (
        <p className="ai-prompt-error" role="alert">
          {chatState.error}
        </p>
      )}

      <div className="review-ai-composer">
        <input
          type="text"
          value={chatState.prompt}
          placeholder={`Ask AI to edit ${activeScope === "all" ? stepTitle.toLowerCase() : sectionLabel(activeScope).toLowerCase()}…`}
          aria-label={`Ask AI about ${stepTitle}`}
          maxLength={500}
          disabled={chatState.busy || disabled}
          onChange={(event) => {
            const value = event.target.value;
            onUpdateChat((prev) => ({ ...prev, prompt: value }));
          }}
          onKeyDown={handleKeyDown}
        />
        <Button variant="primary"
          disabled={
            chatState.busy || disabled || chatState.prompt.trim() === ""
          }
          onClick={() => void submitPrompt()}
        >
          {chatState.busy ? (
            <>
              <span className="spinner" aria-hidden="true" /> Working…
            </>
          ) : (
            "Ask AI"
          )}
        </Button>
      </div>
    </aside>
  );
}
