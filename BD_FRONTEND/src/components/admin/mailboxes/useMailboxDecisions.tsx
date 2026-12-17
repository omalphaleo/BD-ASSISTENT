"use client";

/**
 * Approve, reject and revoke actions shared by the approval queue and the master directory (T-548).
 *
 * Needed so both tables run the same three decision calls, show the same notice and ask for the
 * same written reason, instead of each copying the logic. It returns the notice text, a busy flag,
 * the three starters and the reason dialog to render. Holds no rule: the server decides what is
 * allowed and its refusals are shown with the fixed sentences of `lib/admin/mailboxes.ts`.
 */
import { useState, type ReactNode } from "react";

import DecisionDialog from "@/components/admin/mailboxes/DecisionDialog";
import {
  approveMailboxApprovalsMailboxIdApprovePost,
  rejectMailboxApprovalsMailboxIdRejectPost,
  revokeMailboxApprovalsMailboxIdRevokePost,
} from "@/lib/admin/mailboxes-api";
import { describeApprovalFailure, isStaleFailure } from "@/lib/admin/mailboxes";

/** The two fields of a mailbox the decisions need. */
export type DecisionTarget = Readonly<{ mailbox_id: string; address: string }>;
export type DecisionNotice = { kind: "success" | "error"; text: string } | null;
type Pending = { action: "reject" | "revoke"; target: DecisionTarget } | null;
type CallResult = { data?: unknown; error?: unknown; response?: Response };

export type MailboxDecisions = Readonly<{
  notice: DecisionNotice;
  busy: boolean;
  approve: (target: DecisionTarget) => void;
  askReject: (target: DecisionTarget) => void;
  askRevoke: (target: DecisionTarget) => void;
  /** Render this once; it is null while no reason is being asked for. */
  dialog: ReactNode;
}>;

/** `onDone` runs after every decision that changed (or may have changed) a mailbox. */
export function useMailboxDecisions(onDone: () => void): MailboxDecisions {
  const [notice, setNotice] = useState<DecisionNotice>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending>(null);

  async function run(call: () => Promise<CallResult>, success: string): Promise<void> {
    setBusy(true);
    setNotice(null);
    try {
      const result = await call();
      if (result.data) {
        setNotice({ kind: "success", text: success });
        onDone();
      } else {
        setNotice({ kind: "error", text: describeApprovalFailure(result.response?.status, result.error) });
        // A stale list is the usual cause of a refusal: show the real state.
        if (isStaleFailure(result.error)) onDone();
      }
    } catch {
      setNotice({ kind: "error", text: describeApprovalFailure(undefined, undefined) });
    }
    setPending(null);
    setBusy(false);
  }

  function approve(target: DecisionTarget) {
    void run(
      () => approveMailboxApprovalsMailboxIdApprovePost({ path: { mailbox_id: target.mailbox_id }, body: {} }),
      `${target.address} was approved.`,
    );
  }

  function decide(note: string) {
    if (!pending) return;
    const { action, target } = pending;
    const path = { mailbox_id: target.mailbox_id };
    if (action === "reject") {
      void run(() => rejectMailboxApprovalsMailboxIdRejectPost({ path, body: { note } }), `${target.address} was rejected.`);
    } else {
      void run(() => revokeMailboxApprovalsMailboxIdRevokePost({ path, body: { note } }), `${target.address} was revoked.`);
    }
  }

  const dialog = pending ? (
    <DecisionDialog
      title={pending.action === "reject" ? "Reject this connection?" : "Revoke this mailbox?"}
      confirmLabel={pending.action === "reject" ? "Reject" : "Revoke"}
      busy={busy}
      onConfirm={decide}
      onCancel={() => setPending(null)}
    >
      {pending.action === "reject" ? (
        <p>
          {pending.target.address} will not be allowed to send. Its Microsoft connection is deleted and the owner
          is told why.
        </p>
      ) : (
        <p>
          Sending from {pending.target.address} stops now, queued mail is held and its Microsoft connection is
          deleted. The owner is told why and must reconnect.
        </p>
      )}
    </DecisionDialog>
  ) : null;

  return {
    notice,
    busy,
    approve,
    askReject: (target) => setPending({ action: "reject", target }),
    askRevoke: (target) => setPending({ action: "revoke", target }),
    dialog,
  };
}
