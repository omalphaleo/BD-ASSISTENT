"use client";

/**
 * Inspect and edit one queued email from the execution monitor.
 *
 * Needed so a rep who paused a campaign can read an unsent email and correct its subject or body.
 * The email text is shown in plain form fields, never as HTML. Saving changes the campaign to
 * "Pending Admin Approval" on the server; whether the email is editable at all is decided by the
 * server (`editable`), so a sent or running email opens read-only.
 */
import { useEffect, useState } from "react";

import {
  editMessageCampaignsCampaignIdMessagesMessageIdPatch,
  getMessageCampaignsCampaignIdMessagesMessageIdGet,
  type MessageDetail,
} from "@/lib/monitor/api";
import {
  describeMonitorFailure,
  messageStatusLabel,
} from "@/lib/monitor/monitor";

type Props = Readonly<{
  campaignId: string;
  messageId: string;
  onClose: () => void;
  onSaved: () => void;
}>;

export default function EditMessagePanel({
  campaignId,
  messageId,
  onClose,
  onSaved,
}: Props) {
  const [detail, setDetail] = useState<MessageDetail | null>(null);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result = await getMessageCampaignsCampaignIdMessagesMessageIdGet({
          path: { campaign_id: campaignId, message_id: messageId },
        });
        if (cancelled) return;
        if (result.data) {
          setDetail(result.data);
          setSubject(result.data.subject ?? "");
          setBody(result.data.body ?? "");
        } else {
          setError(
            describeMonitorFailure(result.response?.status, result.error),
          );
        }
      } catch {
        if (!cancelled) setError(describeMonitorFailure(undefined, undefined));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [campaignId, messageId]);

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const result = await editMessageCampaignsCampaignIdMessagesMessageIdPatch(
        {
          path: { campaign_id: campaignId, message_id: messageId },
          body: { subject, body },
        },
      );
      if (result.data) {
        onSaved();
        return;
      }
      setError(describeMonitorFailure(result.response?.status, result.error));
    } catch {
      setError(describeMonitorFailure(undefined, undefined));
    }
    setSaving(false);
  }

  const editable = detail?.editable === true;
  return (
    <section
      className="card monitor-edit"
      role="dialog"
      aria-label="Inspect email"
    >
      <div className="campaign-card-head">
        <h2 className="campaign-card-title">
          {editable ? "Edit unsent email" : "Inspect email"}
        </h2>
        <button
          className="button button-secondary"
          type="button"
          onClick={onClose}
        >
          Close
        </button>
      </div>
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {!detail && !error && <p aria-live="polite">Loading the email…</p>}
      {detail && (
        <>
          <p className="monitor-muted">
            To {detail.recipient_name} ({detail.recipient_address}) ·{" "}
            {messageStatusLabel(detail.status)}
          </p>
          <div className="field">
            <label htmlFor="monitor-subject">Subject</label>
            <input
              id="monitor-subject"
              type="text"
              maxLength={255}
              value={subject}
              readOnly={!editable}
              onChange={(event) => setSubject(event.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="monitor-body">Body</label>
            <textarea
              id="monitor-body"
              rows={12}
              value={body}
              readOnly={!editable}
              onChange={(event) => setBody(event.target.value)}
            />
          </div>
          {editable ? (
            <div className="row-actions">
              <button
                className="button"
                type="button"
                disabled={saving || !subject.trim() || !body.trim()}
                onClick={() => void save()}
              >
                Save changes
              </button>
              <span className="monitor-muted">
                Saving sends the campaign to an admin for approval before it can
                resume.
              </span>
            </div>
          ) : (
            <p className="monitor-muted">
              This email can only be edited while it is unsent and the campaign
              is paused.
            </p>
          )}
        </>
      )}
    </section>
  );
}
