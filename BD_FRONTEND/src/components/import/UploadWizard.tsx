"use client";

/**
 * Upload step of the import wizard (task M2-A1 UI).
 *
 * Needed so a user can send a CSV or XLSX file, see the duplicate-file warning (D-109) and pick
 * the worksheet of a multi-sheet workbook. It calls only the generated `/imports` client
 * functions; every decision (file type, size, duplicates, who may choose a sheet) is the
 * server's, and the component shows the server's fixed messages. The later steps (profile,
 * mapping, preview) live in their own components, hosted by ImportWizard (M2-A2 UI).
 *
 * T-636: the form step shows five clear states (idle, file selected, uploading with a
 * progress bar, a success banner, an error banner). T-679: the box is blue with no file, green
 * once one is chosen and red when the server refused it. The upload call is a plain request without
 * progress events, so the bar is indeterminate. When the host gives `onUploaded` the form stays on
 * the page after a successful upload (banner + reset) instead of leaving it; the file is processed
 * exactly as before.
 */
import { useEffect, useRef, useState, type FormEvent } from "react";

// Imported for its side effect: it points the generated client at the backend and adds the CSRF
// header and the 401 redirect. The generated functions are then called directly.
import "@/lib/api-client";
import {
  CheckCircleIcon,
  CheckIcon,
  CloudUploadIcon,
  TrashIcon,
  XIcon,
} from "@/components/import/ImportProgressIcons";
import {
  chooseWorksheetImportsImportIdWorksheetPost,
  uploadImportFileImportsUploadPost,
} from "@/lib/api/sdk.gen";
import TruncatedText from "@/components/ui/TruncatedText";
import type { DuplicateFileResponse, UploadResponse } from "@/lib/api/types.gen";
import { formatDateTimeIST } from "@/lib/datetime";
import { errorMessage } from "@/lib/import/errors";

const ACCEPTED_FILE_TYPES = ".csv,.xlsx";
const DUPLICATE_CODE = "duplicate_file";
const MESSAGE_UPLOAD_FAILED = "Upload failed.";

/** "12 KB" / "1.4 MB" for the chosen file. */
function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** What the success banner remembers about the finished upload. */
type UploadedNote = Readonly<{ filename: string; rows: number }>;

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
  onUploaded,
  onUploadStart,
}: Readonly<{
  onReady?: (upload: UploadResponse) => void;
  /** Stay on the page after an upload: the host refreshes its history and highlights the new row. */
  onUploaded?: (upload: UploadResponse) => void;
  /** Called when a new upload begins (the host clears its highlight). */
  onUploadStart?: () => void;
}> = {}) {
  const [file, setFile] = useState<File | null>(null);
  const [step, setStep] = useState<Step>({ kind: "form" });
  const [worksheet, setWorksheet] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  // T-636: the API's own failure text (shown as the red banner) and the last finished upload.
  const [uploadFailure, setUploadFailure] = useState<string | null>(null);
  const [uploadedNote, setUploadedNote] = useState<UploadedNote | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const uploadButtonRef = useRef<HTMLButtonElement>(null);
  const chooseButtonRef = useRef<HTMLButtonElement>(null);
  // Bumped by "Remove" so keyboard focus moves to "Choose file" instead of being lost.
  const [removeTick, setRemoveTick] = useState(0);
  useEffect(() => {
    if (removeTick > 0) chooseButtonRef.current?.focus();
  }, [removeTick]);
  const openPicker = () => fileInputRef.current?.click();
  // Bumped after a finished upload so focus returns to the Upload button once the form is back.
  const [focusTick, setFocusTick] = useState(0);
  useEffect(() => {
    if (focusTick > 0) uploadButtonRef.current?.focus();
  }, [focusTick]);

  /** Chooses (or drops) a file: any earlier message, failure or success banner goes away at once. */
  function chooseFile(next: File | null) {
    setFile(next);
    setError(null);
    setUploadFailure(null);
    setUploadedNote(null);
  }

  /** A finished upload that stays on this page: banner, empty drop box, focus back on Upload. */
  function finishHere(uploaded: UploadResponse) {
    setUploadedNote({ filename: uploaded.filename, rows: uploaded.row_count });
    setFile(null);
    setStep({ kind: "form" });
    onUploaded?.(uploaded);
    setFocusTick((tick) => tick + 1);
  }

  /** Sends the file; `allowDuplicate` is true only after the user chose "Import anyway". */
  async function upload(allowDuplicate: boolean) {
    if (busy) return; // a second click while uploading is ignored
    // No file: nothing to send (the Upload button is disabled; this also covers the Enter key).
    if (!file) return;
    setError(null);
    setUploadFailure(null);
    setUploadedNote(null);
    onUploadStart?.();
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
      } else if (onUploaded) {
        finishHere(uploaded);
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
    // The real reason from the API; the file stays selected so the button can say "Try again".
    setUploadFailure(errorMessage(result.error, result.response));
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
      if (onUploaded) {
        finishHere(chosen);
      } else if (onReady) {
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
    <form className="card upload-card" onSubmit={handleSubmit}>
      {/* T-650: the messages sit ABOVE the drop box, so when one appears it moves the drop box and
          the Upload button down together; the button stays 16px below the box. */}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {uploadFailure && (
        <p className="notice notice-error" role="alert">
          {MESSAGE_UPLOAD_FAILED} {uploadFailure}
        </p>
      )}
      {uploadedNote && (
        <div className="notice notice-success" role="status">
          <span>
            Upload complete. {uploadedNote.filename} ({uploadedNote.rows.toLocaleString("en-US")}{" "}
            {uploadedNote.rows === 1 ? "row" : "rows"}) was uploaded. It is the top row in Upload
            history below. Next: open it with its file name link in Upload history to map the
            columns and press Start import.
          </span>
          <button
            type="button"
            className="notice-close"
            aria-label="Dismiss"
            onClick={() => setUploadedNote(null)}
          >
            ×
          </button>
        </div>
      )}
      {file ? (
        /* File chosen, uploading or refused (T-679). Only the buttons react to a click. A refused
           file is drawn red, never green, and the words say which state it is. */
        <div
          className={uploadFailure ? "upload-box upload-box-error" : "upload-box upload-box-ready"}
          aria-busy={busy}
        >
          {!uploadFailure && (
            <span className="upload-watermark" aria-hidden="true">
              <CheckCircleIcon size={96} />
            </span>
          )}
          <div className="upload-file">
            <span className="upload-file-mark">
              {uploadFailure ? <XIcon size={22} /> : <CheckIcon size={22} />}
            </span>
            <span className="upload-file-text">
              <TruncatedText className="upload-file-name" text={file.name} />
              <span className="upload-hint">
                {formatSize(file.size)} ·{" "}
                {busy ? "Uploading…" : uploadFailure ? "Not uploaded" : "Ready to upload"}
              </span>
            </span>
          </div>
          {busy && (
            // The upload call reports no progress, so the bar is indeterminate (no value).
            <div className="upload-progress" role="progressbar" aria-label="Uploading the file" />
          )}
          <div className="upload-box-actions">
            <button
              className="button button-secondary upload-remove"
              type="button"
              disabled={busy}
              onClick={() => {
                chooseFile(null);
                setRemoveTick((tick) => tick + 1);
              }}
            >
              <TrashIcon size={16} />
              Remove
            </button>
            <button className="button upload-again" type="button" disabled={busy} onClick={openPicker}>
              Choose another file
            </button>
          </div>
        </div>
      ) : (
        /* No file: the whole box opens the picker, also through its button (whose click bubbles
           here, so the picker opens once). The server still validates type and size. */
        <div
          className="upload-box upload-box-empty"
          data-dragging={dragging}
          onClick={openPicker}
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={(event) => {
            // Moving onto the icon or text inside the box is not leaving it.
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
          }}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            chooseFile(event.dataTransfer.files?.[0] ?? null);
          }}
        >
          <span className="upload-box-icon">
            <CloudUploadIcon size={48} />
          </span>
          <strong className="upload-box-title">Upload your file</strong>
          <span className="upload-hint">Drag and drop your file here, or click to browse</span>
          <span className="upload-hint">CSV or XLSX</span>
          <button ref={chooseButtonRef} className="button" type="button">
            Choose file
          </button>
        </div>
      )}
      {/* Outside the boxes, so its own click never bubbles back into them. The buttons are the
          keyboard controls. The value is cleared so the same file can be chosen again. */}
      <input
        ref={fileInputRef}
        className="upload-input"
        type="file"
        name="file"
        aria-label="CSV or XLSX file"
        tabIndex={-1}
        accept={ACCEPTED_FILE_TYPES}
        onChange={(event) => {
          const picked = event.target.files?.[0];
          event.target.value = "";
          if (picked) chooseFile(picked);
        }}
      />
      <p className="upload-actions">
        <button ref={uploadButtonRef} className="button" type="submit" disabled={busy || !file}>
          {busy ? (
            <>
              <span className="upload-spinner" aria-hidden="true" />
              Uploading…
            </>
          ) : uploadFailure ? (
            "Try again"
          ) : (
            "Upload"
          )}
        </button>
      </p>
    </form>
  );
}
