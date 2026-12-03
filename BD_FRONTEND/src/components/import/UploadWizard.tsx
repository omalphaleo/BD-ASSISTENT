"use client";

/**
 * Upload step of the import wizard (task M2-A1 UI).
 *
 * Needed so a user can send a CSV or XLSX file, see the duplicate-file warning (D-109) and pick
 * the worksheet of a multi-sheet workbook. It calls only the generated `/imports` client
 * functions; every decision (file type, size, duplicates, who may choose a sheet) is the
 * server's, and the component shows the server's fixed messages. The later steps (profile,
 * mapping, preview) live in their own components, hosted by ImportWizard (M2-A2 UI).
 */
import { useState, type FormEvent } from "react";

// Imported for its side effect: it points the generated client at the backend and adds the CSRF
// header and the 401 redirect. The generated functions are then called directly.
import "@/lib/api-client";
import {
  chooseWorksheetImportsImportIdWorksheetPost,
  uploadImportFileImportsUploadPost,
} from "@/lib/api/sdk.gen";
import type { DuplicateFileResponse, UploadResponse } from "@/lib/api/types.gen";
import { formatDateTimeIST } from "@/lib/datetime";
import { errorMessage } from "@/lib/import/errors";

const ACCEPTED_FILE_TYPES = ".csv,.xlsx";
const MESSAGE_NO_FILE = "Choose a CSV or XLSX file first.";
const DUPLICATE_CODE = "duplicate_file";

/** What the wizard is showing: the form, the duplicate warning, the picker or the result. */
type Step =
  | { kind: "form" }
  // `pending` is set when the warning came from the sheet choice of an already uploaded
  // workbook: "Import anyway" then re-sends the sheet, "Cancel" returns to the sheet picker.
  | { kind: "duplicate"; warning: DuplicateFileResponse; pending?: UploadResponse }
  | { kind: "worksheet"; upload: UploadResponse }
  | { kind: "ready"; upload: UploadResponse };

/** Formats an ISO timestamp for the duplicate warning in IST. */
function formatWhen(iso: string): string {
  return formatDateTimeIST(iso);
}

/**
 * Renders the upload form and the worksheet/duplicate steps. When `onReady` is given (the
 * wizard host), it is called once the file is ready so the host can show the next step.
 */
export default function UploadWizard({
  onReady,
}: Readonly<{ onReady?: (upload: UploadResponse) => void }> = {}) {
  const [file, setFile] = useState<File | null>(null);
  const [step, setStep] = useState<Step>({ kind: "form" });
  const [worksheet, setWorksheet] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);

  /** Sends the file; `allowDuplicate` is true only after the user chose "Import anyway". */
  async function upload(allowDuplicate: boolean) {
    if (!file) {
      setError(MESSAGE_NO_FILE);
      return;
    }
    setError(null);
    setBusy(true);
    const result = await uploadImportFileImportsUploadPost({
      body: { file, allow_duplicate: allowDuplicate },
    });
    setBusy(false);

    if (result.data) {
      const uploaded = result.data;
      if (uploaded.worksheet === null && uploaded.worksheets.length > 0) {
        // A multi-sheet workbook: the user must pick one before the import can continue.
        const firstSelectable = uploaded.worksheets.find((sheet) => sheet.selectable);
        setWorksheet(firstSelectable?.name ?? "");
        setStep({ kind: "worksheet", upload: uploaded });
      } else if (onReady) {
        onReady(uploaded);
      } else {
        setStep({ kind: "ready", upload: uploaded });
      }
      return;
    }

    const body = result.error as Partial<DuplicateFileResponse> | undefined;
    if (result.response?.status === 409 && body?.code === DUPLICATE_CODE) {
      setStep({ kind: "duplicate", warning: body as DuplicateFileResponse });
      return;
    }
    setError(errorMessage(result.error, result.response));
  }

  /** Form submit: a normal upload (never allows a duplicate). */
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void upload(false);
  }

  /** Sends the chosen worksheet for a multi-sheet workbook. */
  async function submitWorksheet(current: UploadResponse, allowDuplicate: boolean) {
    setError(null);
    setBusy(true);
    const result = await chooseWorksheetImportsImportIdWorksheetPost({
      path: { import_id: current.id },
      body: { worksheet, allow_duplicate: allowDuplicate },
    });
    setBusy(false);

    if (result.data) {
      const chosen = { ...current, ...result.data };
      if (onReady) {
        onReady(chosen);
      } else {
        setStep({ kind: "ready", upload: chosen });
      }
      return;
    }

    // This sheet of this file was imported before (the check is per file and sheet).
    const body = result.error as Partial<DuplicateFileResponse> | undefined;
    if (result.response?.status === 409 && body?.code === DUPLICATE_CODE) {
      setStep({ kind: "duplicate", warning: body as DuplicateFileResponse, pending: current });
      return;
    }
    setError(errorMessage(result.error, result.response));
  }

  /** Sheet form submit: a normal choice (never allows a duplicate). */
  function handleWorksheetSubmit(event: FormEvent<HTMLFormElement>, current: UploadResponse) {
    event.preventDefault();
    void submitWorksheet(current, false);
  }

  /** Back to the empty form (used by "Cancel" on the duplicate warning). */
  function reset() {
    setStep({ kind: "form" });
    setFile(null);
    setError(null);
  }

  if (step.kind === "duplicate") {
    const { warning, pending } = step;
    const when = formatWhen(warning.earlier_uploaded_at);
    const who = warning.earlier_uploaded_by ? ` by ${warning.earlier_uploaded_by}` : "";
    return (
      <section aria-labelledby="duplicate-title">
        <h2 id="duplicate-title">
          {warning.worksheet ? "This sheet was already uploaded" : "This file was already uploaded"}
        </h2>
        <p>
          {warning.worksheet
            ? `Sheet '${warning.worksheet}' from this file was already uploaded on ${when}${who}.`
            : `It was uploaded on ${when}${who}.`}
        </p>
        {error && <p role="alert">{error}</p>}
        <button
          className="button"
          type="button"
          disabled={busy}
          onClick={() => void (pending ? submitWorksheet(pending, true) : upload(true))}
        >
          Import anyway
        </button>{" "}
        <button
          className="button button-secondary"
          type="button"
          disabled={busy}
          onClick={() => (pending ? setStep({ kind: "worksheet", upload: pending }) : reset())}
        >
          {pending ? "Choose another sheet" : "Cancel"}
        </button>
      </section>
    );
  }

  if (step.kind === "worksheet") {
    const { upload: current } = step;
    return (
      <form className="form-narrow" onSubmit={(event) => handleWorksheetSubmit(event, current)}>
        <h2>Choose a worksheet</h2>
        <p>{current.filename} has several worksheets. Pick the one to import.</p>
        <label className="field">
          <span>Worksheet</span>
          <select value={worksheet} onChange={(event) => setWorksheet(event.target.value)}>
            {current.worksheets.map((sheet) => (
              <option key={sheet.name} value={sheet.name} disabled={!sheet.selectable}>
                {sheet.name} ({sheet.row_count} rows
                {sheet.selectable ? "" : ", not usable"})
              </option>
            ))}
          </select>
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="form-actions">
          <button className="button" type="submit" disabled={busy || !worksheet}>
            {busy ? "Saving…" : "Use this worksheet"}
          </button>
        </div>
      </form>
    );
  }

  if (step.kind === "ready") {
    const { upload: current } = step;
    return (
      <section aria-labelledby="ready-title">
        <h2 id="ready-title">File received</h2>
        <p>
          {current.filename}
          {current.worksheet ? `, worksheet ${current.worksheet}` : ""}: {current.row_count} rows.
        </p>
        <button className="button button-secondary" type="button" onClick={reset}>
          Upload another file
        </button>
      </section>
    );
  }

  return (
    <form onSubmit={handleSubmit}>
      {/* Drag-and-drop zone; the real file input inside it stays keyboard-focusable. The server
          still validates type and size, so the drop handler only checks that a file arrived. */}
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
            <span className="muted">CSV or XLSX</span>
          </>
        )}
        <input
          type="file"
          name="file"
          aria-label="CSV or XLSX file"
          accept={ACCEPTED_FILE_TYPES}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </label>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <p>
        <button className="button" type="submit" disabled={busy}>
          {busy ? "Uploading…" : "Upload"}
        </button>
      </p>
    </form>
  );
}
