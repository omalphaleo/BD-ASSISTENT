"use client";

/**
 * The "Upload document" dialog (task T-610): drag-and-drop zone, upload and readable errors.
 *
 * Needed so an admin can add a PDF, DOCX, TXT or MD file as a knowledge source. It reuses the
 * drop zone pattern of the import upload step. The server decides everything (type, 10 MB limit,
 * scanned PDFs, duplicates) and its fixed sentences are shown as they are. The browser fetch API
 * reports no upload progress, so progress is an indeterminate bar while the request runs. A
 * duplicate (same content already added) is shown as "Already added" with a link to that source.
 */
import { useState } from "react";

import styles from "./KnowledgeSources.module.css";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import {
  ACCEPTED_DOCUMENT_TYPES,
  describeUploadFailure,
  UPLOAD_HINT,
  uploadKnowledgeDocumentKnowledgeSourcesUploadPost,
  type SourceResponse,
} from "@/lib/content/knowledgeSources";

/** Renders the dialog; `onAdded` gets a new source, `onShowSource` a duplicate's existing one. */
export default function KnowledgeUploadDialog({
  onClose,
  onAdded,
  onShowSource,
}: Readonly<{
  onClose: () => void;
  onAdded: (source: SourceResponse) => void;
  onShowSource: (sourceId: string) => void;
}>) {
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [existing, setExisting] = useState<SourceResponse | null>(null);

  async function upload() {
    if (!file) {
      setError("Choose a PDF, DOCX, TXT or MD file first.");
      return;
    }
    setError(null);
    setBusy(true);
    const result = await uploadKnowledgeDocumentKnowledgeSourcesUploadPost({ body: { file } });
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
          This document was already added as <strong>{existing.name}</strong>. Nothing new was stored.
        </p>
      </Dialog>
    );
  }

  return (
    <Dialog
      title="Upload document"
      description={UPLOAD_HINT}
      onClose={onClose}
      closeLabel="Close"
      dismissOnBackdrop={!busy}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void upload()}>
            Upload
          </Button>
        </>
      }
    >
      {/* Same drop zone as the import upload step; the real input stays keyboard-focusable. */}
      <label
        className="dropzone"
        data-dragging={dragging}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          setFile(event.dataTransfer.files?.[0] ?? null);
          setError(null);
        }}
      >
        <svg
          className="dropzone-icon"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M12 16V4M7 9l5-5 5 5M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" />
        </svg>
        {file ? (
          <span className="dropzone-file">{file.name}</span>
        ) : (
          <>
            <span className="dropzone-title">Drag a file here or click to browse</span>
            <span className="muted">{UPLOAD_HINT}</span>
          </>
        )}
        <input
          type="file"
          name="file"
          aria-label="Document file"
          accept={ACCEPTED_DOCUMENT_TYPES}
          onChange={(event) => {
            setFile(event.target.files?.[0] ?? null);
            setError(null);
          }}
        />
      </label>
      {busy && <progress className={styles.progress} aria-label="Uploading" />}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </Dialog>
  );
}
