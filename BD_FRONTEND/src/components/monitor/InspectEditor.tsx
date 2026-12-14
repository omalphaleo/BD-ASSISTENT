"use client";

/**
 * Inspect and edit the emails of one lead from the campaign execution monitor.
 *
 * Needed so a rep who paused a campaign edits an unsent email with the same editor as Draft
 * Review: a tab per step (First email, Follow-up 1, Follow-up 2) with a status badge, the lead's
 * name, address and company on top, editable AI sections with live validation badges, and the AI
 * assistant. It reuses `EmailCard` and `EmailAiChat` so both screens look and behave alike.
 * Whether a step is editable is decided by the server (`editable`): a sent step is read-only and
 * shows when it was sent. Saving a step flags the campaign for admin approval on the server.
 * "Remove lead" (T-341, paused campaigns only) asks for confirmation and is disabled, with the server's
 * reason, once any email to the lead was sent; the server decides (`can_remove`) and re-checks.
 */
import { useEffect, useRef, useState } from "react";

import EmailCard from "@/components/review/EmailCard";
import {
  type AssistCall,
  createInitialEmailChatState,
  type EmailChatState,
} from "@/components/review/EmailAiChat";
import {
  assistMessageCampaignsCampaignIdMessagesMessageIdAiAssistPost,
  editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch,
  setMessageCheckIgnoredCampaignsCampaignIdMessagesMessageIdChecksCheckIgnorePut,
  inspectMessageCampaignsCampaignIdMessagesMessageIdInspectGet,
  removeLeadCampaignsCampaignIdMessagesMessageIdRemoveLeadPost,
  type InspectResponse,
  type InspectStep,
  type ValidatorCheck,
} from "@/lib/monitor/api";
import { describeMonitorFailure, stepBadge } from "@/lib/monitor/monitor";
import { formatWhen } from "@/lib/outbox/outbox";

const STEP_TITLES: Record<number, string> = {
  1: "First email",
  2: "Follow-up 1",
  3: "Follow-up 2",
};

type Props = Readonly<{
  campaignId: string;
  /** The queue row the rep pressed Inspect on; its step opens first. */
  messageId: string;
  onClose: () => void;
  /** Called after a save, so the monitor refreshes and shows the approval notice. */
  onSaved: () => void;
  /** Called after the lead was removed, so the monitor refreshes its counters and closes this. */
  onRemoved?: () => void;
}>;

export default function InspectEditor({
  campaignId,
  messageId,
  onClose,
  onSaved,
  onRemoved,
}: Props) {
  const rootRef = useRef<HTMLElement>(null);
  const [view, setView] = useState<InspectResponse | null>(null);
  const [activeStep, setActiveStep] = useState<number | null>(null);
  const [chats, setChats] = useState<Record<number, EmailChatState>>({});
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // "Remove lead" asks for confirmation first; `removing` blocks a double click while it runs.
  const [confirmingRemove, setConfirmingRemove] = useState(false);
  const [removing, setRemoving] = useState(false);
  // Mandatory reasons (T-253): one for saving an edit, one for removing the lead.
  const [editReason, setEditReason] = useState("");
  const [removeReason, setRemoveReason] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const result =
          await inspectMessageCampaignsCampaignIdMessagesMessageIdInspectGet({
            path: { campaign_id: campaignId, message_id: messageId },
          });
        if (cancelled) return;
        if (result.data) {
          setView(result.data);
          const opened = result.data.steps.find(
            (s) => s.message_id === messageId,
          );
          setActiveStep(opened?.step ?? result.data.steps[0]?.step ?? null);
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

  // Put the cursor in the first editable field once the email has loaded (T-369). The page is
  // already scrolling here, so the focus must not scroll again.
  const loaded = view !== null;
  useEffect(() => {
    if (loaded) {
      rootRef.current
        ?.querySelector("textarea")
        ?.focus({ preventScroll: true });
    }
  }, [loaded]);

  const current: InspectStep | undefined = view?.steps.find(
    (s) => s.step === activeStep,
  );

  /** Saves the changed AI sections of the open step; true when the server accepted them. */
  async function save(
    step: number,
    sections: Record<string, string>,
  ): Promise<boolean> {
    const target = view?.steps.find((s) => s.step === step);
    if (!target?.message_id) return false;
    if (editReason.trim() === "") {
      setError("Write the reason for this edit before saving.");
      return false;
    }
    setSaving(true);
    setError(null);
    try {
      const result =
        await editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch(
          {
            path: { campaign_id: campaignId, message_id: target.message_id },
            body: { ai_sections: sections, change_reason: editReason.trim() },
          },
        );
      if (result.data) {
        setView(result.data);
        setEditReason("");
        onSaved();
        setSaving(false);
        return true;
      }
      setError(describeMonitorFailure(result.response?.status, result.error));
    } catch {
      setError(describeMonitorFailure(undefined, undefined));
    }
    setSaving(false);
    return false;
  }

  /**
   * Ignores or restores one check of a step (T-352). Unlike a save, it does not change the text,
   * so the campaign needs no new admin approval and `onSaved` is not called.
   */
  async function ignoreCheck(
    step: number,
    check: ValidatorCheck,
    ignored: boolean,
  ): Promise<boolean> {
    const target = view?.steps.find((s) => s.step === step);
    if (!target?.message_id) return false;
    setSaving(true);
    setError(null);
    try {
      const result =
        await setMessageCheckIgnoredCampaignsCampaignIdMessagesMessageIdChecksCheckIgnorePut(
          {
            path: {
              campaign_id: campaignId,
              message_id: target.message_id,
              check,
            },
            body: { ignored },
          },
        );
      if (result.data) {
        setView(result.data);
        setSaving(false);
        return true;
      }
      setError(describeMonitorFailure(result.response?.status, result.error));
    } catch {
      setError(describeMonitorFailure(undefined, undefined));
    }
    setSaving(false);
    return false;
  }

  /** Removes the lead and its unsent emails; the server refuses once an email was sent. */
  async function removeLead() {
    setRemoving(true);
    setError(null);
    try {
      const result =
        await removeLeadCampaignsCampaignIdMessagesMessageIdRemoveLeadPost({
          path: { campaign_id: campaignId, message_id: messageId },
          body: { change_reason: removeReason.trim() },
        });
      if (result.data) {
        onRemoved?.();
        return;
      }
      setConfirmingRemove(false);
      setError(describeMonitorFailure(result.response?.status, result.error));
    } catch {
      setConfirmingRemove(false);
      setError(describeMonitorFailure(undefined, undefined));
    }
    setRemoving(false);
  }

  /** The AI call of one step: it goes to the step's own queue message, never to another email. */
  function assistFor(step: InspectStep): AssistCall | undefined {
    const stepMessageId = step.message_id;
    if (!stepMessageId) return undefined;
    return (body) =>
      assistMessageCampaignsCampaignIdMessagesMessageIdAiAssistPost({
        path: { campaign_id: campaignId, message_id: stepMessageId },
        body,
      });
  }

  function updateChat(
    step: number,
    updater: (prev: EmailChatState) => EmailChatState,
  ) {
    setChats((all) => ({
      ...all,
      [step]: updater(all[step] ?? createInitialEmailChatState()),
    }));
  }

  return (
    <section
      ref={rootRef}
      className="card monitor-edit"
      role="dialog"
      aria-label="Inspect email"
    >
      <div className="campaign-card-head">
        <div>
          <h2 className="campaign-card-title">Inspect email</h2>
          {view && (
            <p className="monitor-muted">
              To {view.recipient_name} ({view.recipient_address})
              {view.company_name ? ` · ${view.company_name}` : ""}
            </p>
          )}
        </div>
        <div className="row-actions monitor-inspect-actions">
          {view &&
            (view.can_remove || view.remove_block_reason) &&
            !confirmingRemove && (
              <button
                className="button button-danger"
                type="button"
                disabled={!view.can_remove}
                title={view.remove_block_reason ?? undefined}
                onClick={() => setConfirmingRemove(true)}
              >
                Remove lead
              </button>
            )}
          <button
            className="button button-secondary"
            type="button"
            onClick={onClose}
          >
            Close
          </button>
        </div>
      </div>
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {!view && !error && <p aria-live="polite">Loading the email…</p>}
      {view && view.remove_block_reason && (
        <p className="monitor-muted monitor-remove-reason">
          {view.remove_block_reason}
        </p>
      )}
      {view && confirmingRemove && (
        <div
          className="notice notice-error monitor-remove-confirm"
          role="alertdialog"
          aria-label="Confirm removal"
        >
          <p>
            Remove <strong>{view.recipient_name}</strong> from this campaign?
            Their unsent emails are deleted and cannot be restored. This is
            recorded in the activity log and shown to the admin.
          </p>
          <label htmlFor="remove-reason">Reason for deletion (required)</label>
          <textarea
            id="remove-reason"
            rows={2}
            maxLength={2000}
            value={removeReason}
            onChange={(event) => setRemoveReason(event.target.value)}
          />
          <div className="row-actions">
            <button
              className="button button-danger"
              type="button"
              disabled={removing || removeReason.trim() === ""}
              onClick={() => void removeLead()}
            >
              Yes, remove lead
            </button>
            <button
              className="button button-secondary"
              type="button"
              disabled={removing}
              onClick={() => setConfirmingRemove(false)}
            >
              Keep lead
            </button>
          </div>
        </div>
      )}
      {view && (
        <>
          <div className="tabs" role="tablist" aria-label="Email steps">
            {view.steps.map((step) => {
              const badge = stepBadge(
                step.status,
                step.email.validation_status,
              );
              return (
                <button
                  key={step.step}
                  type="button"
                  role="tab"
                  className="tab"
                  aria-selected={step.step === activeStep}
                  aria-current={step.step === activeStep ? "page" : undefined}
                  onClick={() => setActiveStep(step.step)}
                >
                  {STEP_TITLES[step.step] ?? `Email ${step.step}`}{" "}
                  <span className={badge.className}>{badge.label}</span>
                </button>
              );
            })}
          </div>
          {current && (
            <EmailCard
              key={current.step}
              assist={assistFor(current)}
              email={current.email}
              leadName={view.recipient_name}
              expanded
              canEdit={current.editable}
              busy={saving}
              note={
                current.status === "sent" && current.sent_at
                  ? `Sent ${formatWhen(current.sent_at)}. A sent email cannot be changed.`
                  : current.editable
                    ? "Saving records the change and your reason. Submit the changes for admin approval before the campaign can resume."
                    : "This email can only be edited while it is unsent and the campaign is paused."
              }
              // The reason is asked for right above Save, and only while the rep is editing.
              beforeSave={(hasChanges) =>
                hasChanges ? (
                  <div className="field monitor-edit-reason">
                    <label htmlFor="edit-reason">
                      Reason for edit (required)
                    </label>
                    <textarea
                      id="edit-reason"
                      rows={2}
                      maxLength={2000}
                      value={editReason}
                      onChange={(event) => setEditReason(event.target.value)}
                    />
                  </div>
                ) : null
              }
              chatState={chats[current.step] ?? createInitialEmailChatState()}
              onToggle={() => undefined}
              onSave={save}
              onIgnoreCheck={ignoreCheck}
              onUpdateChat={(updater) => updateChat(current.step, updater)}
            />
          )}
        </>
      )}
    </section>
  );
}
