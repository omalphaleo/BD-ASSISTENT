"use client";

/**
 * The Simulate reply form: inject a fake prospect reply to a sent email (task M6-B7).
 *
 * Needed so a demo or QA run can watch the whole reply pipeline (triage, opt-out, bell alert)
 * without Microsoft 365. It is shown only while test mode is on (`useRealSendingEnabled()` is
 * false; the server also refuses with 409 when a real sender is active, and only admins may call
 * it). Submitting stores the reply and queues triage in the worker, so the reply appears in
 * Replies shortly; this screen holds no rule and just shows the server's answer.
 */
import Link from "next/link";
import { useState } from "react";

import Button from "@/components/ui/Button";
import FormField from "@/components/ui/FormField";
import PageHeader from "@/components/ui/PageHeader";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import TextField from "@/components/ui/TextField";
import styles from "@/components/ui/ui.module.css";
import { useRealSendingEnabled } from "@/lib/use-sending-mode";
import {
  MAX_REPLY_BODY_LENGTH,
  MAX_REPLY_SUBJECT_LENGTH,
  SAMPLE_REPLIES,
  sampleText,
  sentEmailLabel,
} from "@/lib/replies/simulate";
import {
  simulateReply,
  useReplyCampaignOptions,
  useSentEmails,
  type SimulateResult,
} from "@/lib/replies/use-replies";

/** Renders the form in test mode, or a note that explains why it is unavailable. */
export default function SimulateReplyForm() {
  const realSending = useRealSendingEnabled();
  const [campaign, setCampaign] = useState("");
  const [messageId, setMessageId] = useState("");
  const [body, setBody] = useState("");
  const [subject, setSubject] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SimulateResult | null>(null);
  const campaigns = useReplyCampaignOptions().data?.items ?? [];
  const sent = useSentEmails(campaign || undefined);

  const header = (
    <PageHeader
      title="Simulate reply"
      description="Inject a fake reply to a sent email. It goes through the same triage as a real one."
    />
  );
  if (realSending === null) return <Skeleton label="Checking the sending mode…" lines={3} />;
  if (realSending) {
    return (
      <section className="ui-page">
        {header}
        <p className="notice notice-info">
          Simulate reply is available only in test mode, while real sending is off.
        </p>
      </section>
    );
  }

  async function submit() {
    setBusy(true);
    setResult(null);
    const outcome = await simulateReply(messageId, body, subject.trim());
    setBusy(false);
    setResult(outcome);
    if (outcome.accepted) {
      setBody("");
      setSubject("");
    }
  }

  const emails = sent.data?.items ?? [];
  const canSubmit = messageId !== "" && body.trim() !== "" && body.length <= MAX_REPLY_BODY_LENGTH;
  return (
    <section className="ui-page">
      {header}
      <form
        className="card"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (canSubmit) void submit();
        }}
      >
        <Select
          label="Campaign"
          helperText="Optional: narrows the list of sent emails."
          value={campaign}
          onChange={(event) => {
            setCampaign(event.target.value);
            setMessageId("");
          }}
        >
          <option value="">All campaigns</option>
          {campaigns.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
        <Select
          label="Email to reply to"
          helperText="The 50 newest sent emails."
          value={messageId}
          onChange={(event) => setMessageId(event.target.value)}
        >
          <option value="">{sent.loading ? "Loading…" : "Choose a sent email…"}</option>
          {emails.map((item) => (
            <option key={item.message_id} value={item.message_id}>
              {sentEmailLabel(item)}
            </option>
          ))}
        </Select>
        {!sent.loading && !sent.error && emails.length === 0 && (
          <p className="notice notice-info">No sent emails yet. Send a campaign first.</p>
        )}
        {sent.error && (
          <p className="notice notice-error" role="alert">
            {sent.error}
          </p>
        )}
        <Select
          label="Sample reply"
          helperText="Fills the text below; edit it as you like. The category is decided by the classifier, so a sample is a likely wording, not a promise."
          value=""
          onChange={(event) => {
            if (event.target.value) setBody(sampleText(event.target.value));
          }}
        >
          <option value="">Choose a sample…</option>
          {SAMPLE_REPLIES.map((sample) => (
            <option key={sample.id} value={sample.id}>
              {sample.label}
            </option>
          ))}
        </Select>
        <FormField
          label="Reply text"
          required
          help={`${body.length.toLocaleString("en-US")} / ${MAX_REPLY_BODY_LENGTH.toLocaleString("en-US")} characters`}
        >
          <textarea
            className={styles.control}
            rows={6}
            maxLength={MAX_REPLY_BODY_LENGTH}
            value={body}
            onChange={(event) => setBody(event.target.value)}
          />
        </FormField>
        <TextField
          label="Subject"
          helperText="Leave empty for “Re:” plus the original subject."
          maxLength={MAX_REPLY_SUBJECT_LENGTH}
          value={subject}
          onChange={(event) => setSubject(event.target.value)}
        />
        <div className="row-actions">
          <Button
            type="submit"
            variant="primary"
            loading={busy}
            disabled={!canSubmit}
            disabledReason="Choose an email and enter the reply text"
          >
            Simulate reply
          </Button>
        </div>
      </form>

      {result?.error && (
        <p className="notice notice-error" role="alert">
          {result.error}
        </p>
      )}
      {result?.accepted && (
        <p className="notice notice-success" role="status">
          Reply stored.{" "}
          {result.accepted.triage_queued
            ? "It is classified in the background and appears in Replies shortly."
            : "A classification job for it was already waiting."}{" "}
          <Link className="campaign-table-link" href="/replies">
            Open Replies
          </Link>
        </p>
      )}
    </section>
  );
}
