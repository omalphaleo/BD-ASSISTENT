"use client";

/**
 * One reply with its whole conversation and the rep's two actions (task M6-B6, T-675).
 *
 * Needed so a rep reads what the prospect wrote, sees how it was classified, labels an unclear
 * reply, and returns after answering in Outlook to mark it handled so the reminders stop (D-105).
 * "Mark handled" opens a dialog to accept the AI's result or choose one.
 * Every email is plain text shown escaped (never injected as HTML). Whether the viewer may act is
 * the server's `can_act`; this screen only hides the controls and explains why. Relabel and
 * "Mark handled" save only after confirmation, and the server's updated reply replaces what is
 * shown.
 */
import Link from "next/link";
import { useState } from "react";

import HandleReplyDialog from "@/components/replies/HandleReplyDialog";
import ReplyThread from "@/components/replies/ReplyThread";
import Button from "@/components/ui/Button";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import PageHeader from "@/components/ui/PageHeader";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import { useToast } from "@/components/ui/Toast";
import type { ReplyCategory, ReplyDetail as ReplyDetailData } from "@/lib/replies/api";
import {
  categoryBadgeClass,
  categoryLabel,
  confidenceLabel,
  formatWhen,
  handledSummary,
  LABEL_OPTIONS,
  methodLabel,
  replyState,
} from "@/lib/replies/replies";
import {
  markReplyHandled,
  relabelReply,
  loadReply,
  useReplyDetail,
  type ActionResult,
} from "@/lib/replies/use-replies";
import type { HandleRequest } from "@/lib/replies/api";

/** Renders the reply with the id given. */
export default function ReplyDetail({ replyId }: Readonly<{ replyId: string }>) {
  const { data, error, loading } = useReplyDetail(replyId);
  // The server returns the updated reply after each action; it replaces the loaded copy.
  const [updated, setUpdated] = useState<ReplyDetailData | null>(null);
  const [choice, setChoice] = useState<ReplyCategory | "">("");
  const [pendingLabel, setPendingLabel] = useState<ReplyCategory | null>(null);
  const [handling, setHandling] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const notify = useToast();

  const reply = updated ?? data;
  if (loading) return <Skeleton label="Loading…" lines={6} />;
  if (!reply) {
    return (
      <section className="ui-page">
        <p className="notice notice-error" role="alert">
          {error}
        </p>
        <Link className="campaign-table-link" href="/replies">
          Back to Inbox
        </Link>
      </section>
    );
  }

  /** Shows the outcome of an action; after a refusal it re-reads the reply, which may be newer. */
  async function finish(result: ActionResult, success: string) {
    setBusy(false);
    setPendingLabel(null);
    setHandling(false);
    if (result.reply) {
      setUpdated(result.reply);
      setChoice("");
      notify(success);
      return;
    }
    setActionError(result.error);
    const latest = await loadReply(replyId);
    if (latest) setUpdated(latest);
  }

  async function applyLabel(category: ReplyCategory) {
    setBusy(true);
    setActionError(null);
    await finish(await relabelReply(replyId, category), "Reply labeled");
  }

  async function markHandled(request: HandleRequest) {
    setBusy(true);
    setActionError(null);
    await finish(await markReplyHandled(replyId, request), "Marked as handled");
  }

  const state = replyState(reply);
  return (
    <section className="ui-page">
      <PageHeader
        title={reply.subject || "(no subject)"}
        back={{ href: "/replies", label: "Back to Inbox" }}
        description={
          <>
            From {reply.lead_name} ({reply.from_address}) · Campaign{" "}
            <Link className="campaign-table-link" href={`/campaigns/${reply.campaign_id}`}>
              {reply.campaign_name}
            </Link>{" "}
            · Received {formatWhen(reply.received_at)}
          </>
        }
      />

      <div className="card">
        <p>
          <span className={categoryBadgeClass(reply.category)}>{categoryLabel(reply.category)}</span>{" "}
          <span className={state.badgeClass}>{state.label}</span>
          {reply.is_simulated && (
            <>
              {" "}
              <span className="badge badge-info badge-compact">Simulated</span>
            </>
          )}
        </p>
        <p className="ui-cell-muted">
          Classified by: {methodLabel(reply.method)}
          {reply.confidence !== null && ` · Confidence ${confidenceLabel(reply.confidence)}`}
        </p>
        {reply.auto_opted_out && (
          <p>
            The app opted this sender out on {formatWhen(reply.handled_at)}. No action is needed.
          </p>
        )}
        {reply.handled_at && !reply.auto_opted_out && (
          <>
            <p>
              {handledSummary(reply)} · {formatWhen(reply.handled_at)}
            </p>
            {reply.handled_note && <p className="ui-cell-muted">Note: {reply.handled_note}</p>}
          </>
        )}
      </div>

      <ReplyThread thread={reply.thread} />

      {actionError && (
        <p className="notice notice-error" role="alert">
          {actionError}
        </p>
      )}

      {reply.can_act ? (
        <div className="card">
          {reply.needs_attention && !reply.handled_at && reply.method !== "none" && (
            <div className="outbox-filter-row">
              <Select
                label="Label this reply as"
                wrapperClassName="outbox-filter-field"
                value={choice}
                onChange={(event) => setChoice(event.target.value as ReplyCategory | "")}
              >
                <option value="">Choose a category…</option>
                {LABEL_OPTIONS.map((category) => (
                  <option key={category} value={category}>
                    {categoryLabel(category)}
                  </option>
                ))}
              </Select>
              <Button
                disabled={choice === ""}
                disabledReason="Choose a category first"
                onClick={() => choice && setPendingLabel(choice)}
              >
                Apply label
              </Button>
            </div>
          )}
          <div className="row-actions">
            {!reply.auto_opted_out && (
              <Button
                variant="primary"
                disabled={Boolean(reply.handled_at)}
                disabledReason="Already marked as handled"
                onClick={() => setHandling(true)}
              >
                Mark handled
              </Button>
            )}
            <Button disabled disabledReason="Available with the Microsoft 365 connection (M7)">
              Open in Outlook
            </Button>
          </div>
        </div>
      ) : (
        <>
          <p className="notice notice-info">
            You can read this reply. Only the campaign owner or lead owner can act on it.
          </p>
          <div className="row-actions">
            <Button disabled disabledReason="Available with the Microsoft 365 connection (M7)">
              Open in Outlook
            </Button>
          </div>
        </>
      )}

      {handling && (
        <HandleReplyDialog
          reply={reply}
          busy={busy}
          onConfirm={(request) => void markHandled(request)}
          onCancel={() => setHandling(false)}
        />
      )}
      {pendingLabel && (
        <ConfirmDialog
          title={`Label this reply as ${categoryLabel(pendingLabel)}?`}
          tone="warning"
          confirmLabel="Apply label"
          busy={busy}
          onConfirm={() => void applyLabel(pendingLabel)}
          onCancel={() => setPendingLabel(null)}
        >
          This may stop the sequence and add an opt-out. It can&apos;t be undone here.
        </ConfirmDialog>
      )}
    </section>
  );
}
