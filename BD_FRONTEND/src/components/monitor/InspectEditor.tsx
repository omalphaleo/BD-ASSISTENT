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
 */
import { useEffect, useState } from "react";

import EmailCard from "@/components/review/EmailCard";
import {
  type AssistCall,
  createInitialEmailChatState,
  type EmailChatState,
} from "@/components/review/EmailAiChat";
import {
  assistMessageCampaignsCampaignIdMessagesMessageIdAiAssistPost,
  editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch,
  inspectMessageCampaignsCampaignIdMessagesMessageIdInspectGet,
  type InspectResponse,
  type InspectStep,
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
}>;

export default function InspectEditor({
  campaignId,
  messageId,
  onClose,
  onSaved,
}: Props) {
  const [view, setView] = useState<InspectResponse | null>(null);
  const [activeStep, setActiveStep] = useState<number | null>(null);
  const [chats, setChats] = useState<Record<number, EmailChatState>>({});
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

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
    setSaving(true);
    setError(null);
    try {
      const result =
        await editMessageSectionsCampaignsCampaignIdMessagesMessageIdSectionsPatch(
          {
            path: { campaign_id: campaignId, message_id: target.message_id },
            body: { ai_sections: sections },
          },
        );
      if (result.data) {
        setView(result.data);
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
      {!view && !error && <p aria-live="polite">Loading the email…</p>}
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
                    ? "Saving sends the campaign to an admin for approval before it can resume."
                    : "This email can only be edited while it is unsent and the campaign is paused."
              }
              chatState={chats[current.step] ?? createInitialEmailChatState()}
              onToggle={() => undefined}
              onSave={save}
              onUpdateChat={(updater) => updateChat(current.step, updater)}
            />
          )}
        </>
      )}
    </section>
  );
}
