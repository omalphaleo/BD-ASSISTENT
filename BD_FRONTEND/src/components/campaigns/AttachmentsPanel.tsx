"use client";

/**
 * The attachment panel of one campaign: list, upload, remove and download (T-218).
 *
 * Needed so the owning rep and any admin can attach files that go out with the first email of
 * every lead. Shows the accepted types and the size limit, marks each file "Not scanned" (no
 * scanner yet), and warns that changing files needs the admin to approve again. Managers see the
 * list read-only. Every rule is enforced by the server; this only shows its answers.
 */
import { useEffect, useRef, useState } from "react";

import {
  downloadCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDownloadGet,
  listCampaignAttachmentsCampaignsCampaignIdAttachmentsGet,
  removeCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDelete,
  uploadCampaignAttachmentCampaignsCampaignIdAttachmentsPost,
  type AttachmentListResponse,
  type AttachmentResponse,
} from "@/lib/campaigns/api";
import {
  ATTACHMENT_ACCEPT,
  describeAttachmentFailure,
  formatBytes,
  limitsText,
} from "@/lib/campaigns/attachments";

type Notice = Readonly<{ kind: "success" | "error"; text: string }>;

/** Hands a downloaded blob to the browser under the file's name. */
function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** Renders the panel; `canEdit` is false for a manager, `onChanged` reloads the campaign. */
export default function AttachmentsPanel({
  campaignId,
  canEdit,
  onChanged,
}: Readonly<{ campaignId: string; canEdit: boolean; onChanged: () => void }>) {
  const [listing, setListing] = useState<AttachmentListResponse | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const [reloadCount, setReloadCount] = useState(0);
  const reload = () => setReloadCount((count) => count + 1);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await listCampaignAttachmentsCampaignsCampaignIdAttachmentsGet({
          path: { campaign_id: campaignId },
        });
        if (cancelled) return;
        if (result.data) setListing(result.data);
        else
          setNotice({
            kind: "error",
            text: describeAttachmentFailure(result.response?.status, result.error),
          });
      } catch {
        if (!cancelled) setNotice({ kind: "error", text: describeAttachmentFailure(undefined) });
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [campaignId, reloadCount]);

  async function upload(file: File) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await uploadCampaignAttachmentCampaignsCampaignIdAttachmentsPost({
        path: { campaign_id: campaignId },
        body: { file },
      });
      if (result.data) {
        setNotice({
          kind: "success",
          text: "File attached. An admin must approve the campaign again before it can be sent.",
        });
        reload();
        onChanged();
      } else {
        setNotice({ kind: "error", text: describeAttachmentFailure(result.response?.status, result.error) });
      }
    } catch {
      setNotice({ kind: "error", text: describeAttachmentFailure(undefined) });
    }
    if (input.current) input.current.value = "";
    setBusy(false);
  }

  async function remove(item: AttachmentResponse) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await removeCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDelete({
        path: { campaign_id: campaignId, attachment_id: item.id },
      });
      if (result.response?.ok) {
        setNotice({
          kind: "success",
          text: "File removed. An admin must approve the campaign again before it can be sent.",
        });
        reload();
        onChanged();
      } else {
        setNotice({ kind: "error", text: describeAttachmentFailure(result.response?.status, result.error) });
      }
    } catch {
      setNotice({ kind: "error", text: describeAttachmentFailure(undefined) });
    }
    setBusy(false);
  }

  async function download(item: AttachmentResponse) {
    setNotice(null);
    try {
      const result =
        await downloadCampaignAttachmentCampaignsCampaignIdAttachmentsAttachmentIdDownloadGet({
          path: { campaign_id: campaignId, attachment_id: item.id },
          parseAs: "blob",
        });
      if (result.data instanceof Blob) saveBlob(result.data, item.filename);
      else setNotice({ kind: "error", text: describeAttachmentFailure(result.response?.status, result.error) });
    } catch {
      setNotice({ kind: "error", text: describeAttachmentFailure(undefined) });
    }
  }

  const items = listing?.items ?? [];
  const editable = canEdit && (listing?.editable ?? false);
  const full = listing !== null && items.length >= listing.max_files;

  return (
    <section className="card campaign-table-card" aria-label="Attachments">
      <div className="campaign-card-head">
        <h2 className="campaign-card-title">Attachments</h2>
        {editable && (
          <>
            <input
              ref={input}
              type="file"
              accept={ATTACHMENT_ACCEPT}
              className="visually-hidden"
              aria-label="Choose a file to attach"
              disabled={busy || full}
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void upload(file);
              }}
            />
            <button
              className="button"
              type="button"
              disabled={busy || full}
              onClick={() => input.current?.click()}
            >
              Upload file
            </button>
          </>
        )}
      </div>
      {listing && (
        <p className="campaign-card-meta">{limitsText(listing.max_files, listing.max_total_bytes)}</p>
      )}
      {listing && !listing.editable && (
        <p className="notice notice-info" role="status">
          The campaign is running or finished, so its files are locked.
        </p>
      )}
      {notice && (
        <p className={`notice notice-${notice.kind}`} role={notice.kind === "error" ? "alert" : "status"}>
          {notice.text}
        </p>
      )}
      {listing && items.length === 0 && <p className="campaign-empty-note">No files attached.</p>}
      {items.length > 0 && (
        <ul className="attachment-list">
          {items.map((item) => (
            <li key={item.id} className="attachment-row">
              <span className="attachment-name">{item.filename}</span>
              <span className="campaign-card-meta">{formatBytes(item.size_bytes)}</span>
              <span className="badge" title="No virus scan has run yet">
                Not scanned
              </span>
              <button className="button button-secondary" type="button" onClick={() => void download(item)}>
                Download
              </button>
              {editable && (
                <button
                  className="button button-secondary"
                  type="button"
                  disabled={busy}
                  onClick={() => void remove(item)}
                >
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
