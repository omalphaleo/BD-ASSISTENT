"use client";

/**
 * The "Add text" dialog (task T-610): a name and a large text box with a character counter.
 *
 * Needed so an admin can paste text (notes, a case study) as a knowledge source without a file.
 * The 200,000-character limit is the server's; the counter and `maxLength` only help the person
 * typing. A duplicate (same text already added) is shown as "Already added" with a link.
 */
import { useState } from "react";

import styles from "./KnowledgeSources.module.css";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import TextField from "@/components/ui/TextField";
import {
  addKnowledgeTextKnowledgeSourcesTextPost,
  describeUploadFailure,
  MAX_TEXT_CHARS,
  type SourceResponse,
} from "@/lib/content/knowledgeSources";

/** Renders the dialog; `onAdded` gets a new source, `onShowSource` a duplicate's existing one. */
export default function KnowledgeTextDialog({
  onClose,
  onAdded,
  onShowSource,
}: Readonly<{
  onClose: () => void;
  onAdded: (source: SourceResponse) => void;
  onShowSource: (sourceId: string) => void;
}>) {
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [existing, setExisting] = useState<SourceResponse | null>(null);

  async function save() {
    if (name.trim() === "" || text.trim() === "") {
      setError("Enter a name and some text.");
      return;
    }
    setError(null);
    setBusy(true);
    const result = await addKnowledgeTextKnowledgeSourcesTextPost({
      body: { name: name.trim(), text },
    });
    setBusy(false);
    if (!result.data) {
      setError(describeUploadFailure(result.response?.status, result.error));
      return;
    }
    if (result.data.already_existed) {
      setExisting(result.data.source);
      return;
    }
    onAdded(result.data.source);
  }

  if (existing) {
    return (
      <Dialog
        title="Already added"
        onClose={onClose}
        closeLabel="Close"
        footer={
          <>
            <Button variant="secondary" onClick={onClose}>
              Close
            </Button>
            <Button variant="primary" onClick={() => onShowSource(existing.id)}>
              Show source
            </Button>
          </>
        }
      >
        <p>
          This text was already added as <strong>{existing.name}</strong>. Nothing new was stored.
        </p>
      </Dialog>
    );
  }

  return (
    <Dialog
      title="Add text"
      description="Paste text the AI may learn proof points from. Contact details are removed."
      size="form"
      onClose={onClose}
      closeLabel="Close"
      dismissOnBackdrop={false}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>
            Add text
          </Button>
        </>
      }
    >
      <TextField
        label="Name"
        value={name}
        maxLength={255}
        onChange={(event) => setName(event.target.value)}
      />
      <label className="field">
        <span>Text</span>
        <textarea
          className={styles.textArea}
          value={text}
          maxLength={MAX_TEXT_CHARS}
          onChange={(event) => setText(event.target.value)}
          aria-describedby="knowledge-text-counter"
        />
      </label>
      <p id="knowledge-text-counter" className={`muted ${styles.counter}`}>
        {text.length.toLocaleString("en-US")} / {MAX_TEXT_CHARS.toLocaleString("en-US")} characters
      </p>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </Dialog>
  );
}
