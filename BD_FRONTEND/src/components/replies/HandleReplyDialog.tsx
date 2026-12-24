"use client";

/**
 * The "Mark handled" dialog: accept the AI's result or choose one (T-675).
 *
 * Needed so a rep confirms or corrects what a reply means at the moment they handle it. The reply
 * detail screen opens it and saves the returned choice; nothing is sent until the rep confirms.
 * The server decides whether "Handle by AI" is possible and re-checks every choice.
 */
import { useId, useState } from "react";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import styles from "@/components/ui/ui.module.css";
import type { HandleRequest, ReplyCategory, ReplyDetail } from "@/lib/replies/api";
import { categoryLabel, HANDLED_NOTE_MAX_LENGTH, MANUAL_OPTIONS } from "@/lib/replies/replies";

type Props = Readonly<{
  reply: ReplyDetail;
  busy: boolean;
  onConfirm: (choice: HandleRequest) => void;
  onCancel: () => void;
}>;

/** Renders the two ways to handle a reply; the caller sends the choice. */
export default function HandleReplyDialog({ reply, busy, onConfirm, onCancel }: Props) {
  const [via, setVia] = useState<HandleRequest["via"] | null>(null);
  const [category, setCategory] = useState<ReplyCategory | "">("");
  const [note, setNote] = useState("");
  const id = useId();
  const resultId = `${id}-result`;
  const noteId = `${id}-note`;
  const trimmed = note.trim();
  const isOther = category === "other";

  const ready =
    via === "ai" || (via === "manual" && category !== "" && (!isOther || trimmed !== ""));

  function confirm() {
    if (via === "ai") onConfirm({ via });
    else if (via === "manual" && category !== "") {
      onConfirm({ via, category, note: trimmed || null });
    }
  }

  function close() {
    if (!busy) onCancel();
  }

  return (
    <Dialog
      title="Mark this reply as handled?"
      description={`Mark the reply from ${reply.lead_name} as handled once you have answered in Outlook. Its reminders will stop.`}
      // The close button is the first focusable control, so Shift+Tab from either radio
      // button stays inside the dialog.
      closeLabel="Close"
      dismissOnBackdrop={false}
      onClose={close}
      footer={
        <>
          <Button disabled={busy} onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} disabled={!ready} onClick={confirm}>
            Mark handled
          </Button>
        </>
      }
    >
      <fieldset className={styles.field}>
        <legend className="visually-hidden">How to handle this reply</legend>
        <label className="field field-checkbox">
          <input
            type="radio"
            name={`${id}-via`}
            checked={via === "ai"}
            disabled={reply.ai_result === null || busy}
            onChange={() => setVia("ai")}
          />
          <span>Handle by AI</span>
        </label>
        <p className={styles.helper}>
          {reply.ai_result === null
            ? reply.ai_unavailable_reason
            : `The AI's result: ${categoryLabel(reply.ai_result)}`}
        </p>
        <label className="field field-checkbox">
          <input
            type="radio"
            name={`${id}-via`}
            checked={via === "manual"}
            disabled={busy}
            onChange={() => setVia("manual")}
          />
          <span>Handle manually</span>
        </label>
      </fieldset>

      {via === "manual" && (
        <div className={styles.field}>
          <label className={styles.label} htmlFor={resultId}>
            Result
          </label>
          <select
            id={resultId}
            className={styles.control}
            value={category}
            disabled={busy}
            onChange={(event) => setCategory(event.target.value as ReplyCategory | "")}
          >
            <option value="">Choose a result…</option>
            {MANUAL_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {categoryLabel(option)}
              </option>
            ))}
          </select>
          <label className={styles.label} htmlFor={noteId}>
            {isOther ? "What happened? (required)" : "Note (optional)"}
          </label>
          <textarea
            id={noteId}
            className={styles.control}
            rows={3}
            maxLength={HANDLED_NOTE_MAX_LENGTH}
            required={isOther}
            value={note}
            disabled={busy}
            onChange={(event) => setNote(event.target.value)}
          />
          <p className={styles.helper}>
            {note.length} / {HANDLED_NOTE_MAX_LENGTH}
          </p>
          {reply.lead_opted_out && category !== "" && category !== reply.category && (
            <p className="notice notice-info" role="status">
              This lead stays opted out.
            </p>
          )}
          {!reply.lead_opted_out && category === "unsubscribe" && category !== reply.category && (
            <p className="notice notice-info" role="status">
              This opts the sender out. It can&apos;t be undone here.
            </p>
          )}
        </div>
      )}
    </Dialog>
  );
}
