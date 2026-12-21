"use client";

/**
 * The "Import from website" dialog (task T-613): one address field and readable errors.
 *
 * Needed so an admin can have the company's own public website read as a knowledge source. The
 * server decides everything (allowed domains, address rules, limits) and its fixed sentences are
 * shown as they are; the only client check is that the address starts with http:// or https://.
 * A duplicate (same start address already added) is shown as "Already added" with a link to that
 * source, like the upload and text dialogs.
 */
import { useState } from "react";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import TextField from "@/components/ui/TextField";
import {
  addKnowledgeWebsiteKnowledgeSourcesWebsitePost,
  describeWebsiteFailure,
  looksLikeWebAddress,
  WEBSITE_HELPER,
  type SourceResponse,
} from "@/lib/content/knowledgeSources";

/** Renders the dialog; `onAdded` gets a new source, `onShowSource` a duplicate's existing one. */
export default function KnowledgeWebsiteDialog({
  onClose,
  onAdded,
  onShowSource,
}: Readonly<{
  onClose: () => void;
  onAdded: (source: SourceResponse) => void;
  onShowSource: (sourceId: string) => void;
}>) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [existing, setExisting] = useState<SourceResponse | null>(null);

  async function save() {
    const address = url.trim();
    if (!looksLikeWebAddress(address)) {
      setError("The address must start with http:// or https://.");
      return;
    }
    setError(null);
    setBusy(true);
    const result = await addKnowledgeWebsiteKnowledgeSourcesWebsitePost({ body: { url: address } });
    setBusy(false);
    if (!result.data) {
      setError(describeWebsiteFailure(result.response?.status, result.error));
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
          This website was already added as <strong>{existing.name}</strong>. Nothing new was started.
        </p>
      </Dialog>
    );
  }

  return (
    <Dialog
      title="Import from website"
      description={WEBSITE_HELPER}
      size="form"
      onClose={onClose}
      closeLabel="Close"
      dismissOnBackdrop={!busy}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} disabled={url.trim() === ""} onClick={() => void save()}>
            Import
          </Button>
        </>
      }
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (url.trim() !== "" && !busy) void save();
        }}
      >
        <TextField
          label="Website address"
          inputMode="url"
          placeholder="https://alphaleo.tech/"
          value={url}
          maxLength={2000}
          autoComplete="off"
          onChange={(event) => {
            setUrl(event.target.value);
            setError(null);
          }}
        />
      </form>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </Dialog>
  );
}
