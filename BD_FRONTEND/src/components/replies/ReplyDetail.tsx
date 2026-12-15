"use client";

/**
 * One reply with its whole conversation and the rep's two actions (task M6-B6).
 *
 * Needed so a rep reads what the prospect wrote, sees how it was classified, labels an unclear
 * reply, and returns after answering in Outlook to mark it handled so the reminders stop (D-105).
 * Every email is plain text shown escaped (never injected as HTML). Whether the viewer may act is
 * the server's `can_act`; this screen only hides the controls and explains why. Relabel and
 * "Mark handled" ask for confirmation, and the server's updated reply replaces what is shown.
 */
import Link from "next/link";
import { useState } from "react";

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
  LABEL_OPTIONS,
  methodLabel,
  replyState,
} from "@/lib/replies/replies";
import { markReplyHandled, relabelReply, useReplyDetail, type ActionResult } from "@/lib/replies/use-replies";

/** The action waiting for the rep's confirmation. */
type Pending = Readonly<{ kind: "handled" } | { kind: "label"; category: ReplyCategory }>;

/** Renders the reply with the id given. */
export default function ReplyDetail({ replyId }: Readonly<{ replyId: string }>) {
  const { data, error, loading } = useReplyDetail(replyId);
  // The server returns the updated reply after each action; it replaces the loaded copy.
  const [updated, setUpdated] = useState<ReplyDetailData | null>(null);
  const [choice, setChoice] = useState<ReplyCategory | "">("");
  const [pending, setPending] = useState<Pending | null>(null);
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
          Back to Replies
        </Link>
      </section>
    );
  }

  async function confirm() {
    if (!pending) return;
    setBusy(true);
    setActionError(null);
    const result: ActionResult =
      pending.kind === "handled"
        ? await markReplyHandled(replyId)
        : await relabelReply(replyId, pending.category);
    setBusy(false);
    setPending(null);
    if (result.reply) {
      setUpdated(result.reply);
      setChoice("");
      notify(pending.kind === "handled" ? "Marked as handled" : "Reply labeled");
    } else {
      setActionError(result.error);
    }
  }

  const state = replyState(reply);
  return (
    <section className="ui-page">
      <PageHeader
        title={reply.subject || "(no subject)"}
        back={{ href: "/replies", label: "Back to Replies" }}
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
      </div>

      <section aria-label="Conversation">
        <h2>Conversation</h2>
        {reply.thread.map((entry, index) => (
          <article
            key={`${entry.direction}-${entry.occurred_at}-${index}`}
            className="card"
            aria-current={entry.is_selected ? "true" : undefined}
          >
            <header>
              <strong>{entry.direction === "outbound" ? "Our email" : "Their reply"}</strong>
              {entry.is_selected && <span className="badge badge-compact"> This reply</span>}
              <span className="ui-cell-muted"> · {formatWhen(entry.occurred_at)}</span>
            </header>
            <p>
              <strong>{entry.subject || "(no subject)"}</strong>
            </p>
            {/* Plain text rendered as a React text node (escaped); pre-wrap keeps line breaks. */}
            <div style={{ whiteSpace: "pre-wrap" }}>{entry.text_body}</div>
          </article>
        ))}
      </section>

      {actionError && (
        <p className="notice notice-error" role="alert">
          {actionError}
        </p>
      )}

      {reply.can_act ? (
        <div className="card">
          {reply.needs_attention && (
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
                onClick={() => choice && setPending({ kind: "label", category: choice })}
              >
                Apply label
              </Button>
            </div>
          )}
          <div className="row-actions">
            <Button
              variant="primary"
              disabled={Boolean(reply.handled_at)}
              disabledReason="Already marked as handled"
              onClick={() => setPending({ kind: "handled" })}
            >
              Mark handled
            </Button>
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

      {pending?.kind === "handled" && (
        <ConfirmDialog
          title="Mark this reply as handled?"
          tone="warning"
          confirmLabel="Mark handled"
          busy={busy}
          onConfirm={() => void confirm()}
          onCancel={() => setPending(null)}
        >
          Mark the reply from {reply.lead_name} as handled once you have answered in Outlook. Its
          reminders will stop.
        </ConfirmDialog>
      )}
      {pending?.kind === "label" && (
        <ConfirmDialog
          title={`Label this reply as ${categoryLabel(pending.category)}?`}
          tone="warning"
          confirmLabel="Apply label"
          busy={busy}
          onConfirm={() => void confirm()}
          onCancel={() => setPending(null)}
        >
          This may stop the sequence and add an opt-out. It can&apos;t be undone here.
        </ConfirmDialog>
      )}
    </section>
  );
}
