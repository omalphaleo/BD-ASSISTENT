"use client";

/**
 * The right-hand email preview of the Outbox (T-253).
 *
 * Needed so a user can look at one sent email without leaving the list: it opens in the shared
 * Dialog as a drawer on the right, loads the same detail the full-page view uses, and shows the
 * subject, who it went to, its status and the HTML in the sandboxed iframe (never injected raw).
 * It holds no rule: the server decides who may open a message and whether it has a copy.
 */
import ButtonLink from "@/components/ui/ButtonLink";
import Dialog from "@/components/ui/Dialog";
import Skeleton from "@/components/ui/Skeleton";
import SandboxedEmail from "@/components/outbox/SandboxedEmail";
import { formatWhen, outboxStatusBadgeClass, statusLabel, stepLabel } from "@/lib/outbox/outbox";
import { useOutboxDetail } from "@/lib/outbox/use-outbox";

/** Renders the drawer for the queue row with the id given; `onClose` closes it. */
export default function OutboxPreviewPanel({
  messageId,
  onClose,
}: Readonly<{ messageId: string; onClose: () => void }>) {
  const { data, error, loading } = useOutboxDetail(messageId);
  return (
    <Dialog
      title={data?.subject ?? "Email preview"}
      description={data ? `To ${data.recipient_name} (${data.recipient_address})` : undefined}
      placement="right"
      size="drawerWide"
      closeLabel="Close preview"
      onClose={onClose}
      footer={<ButtonLink href={`/outbox/${messageId}`}>Open full page</ButtonLink>}
    >
      {loading && <Skeleton label="Loading…" lines={6} />}
      {!loading && !data && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {data && (
        <div className="outbox-preview">
          <p className="outbox-preview-meta">
            <span className={outboxStatusBadgeClass(data.status)}>{statusLabel(data.status)}</span>
            <span>{stepLabel(data.step)}</span>
            <span>{data.campaign_name}</span>
            <span>{formatWhen(data.sent_at)}</span>
          </p>
          {data.would_be_blocked_in_real_mode && (
            <p className="notice notice-info">
              This recipient is not on the test-recipient list, so a real send would be blocked.
            </p>
          )}
          <SandboxedEmail html={data.html_body} />
        </div>
      )}
    </Dialog>
  );
}
