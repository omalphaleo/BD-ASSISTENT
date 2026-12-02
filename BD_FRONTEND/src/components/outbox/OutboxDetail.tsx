"use client";

/**
 * One sent email as the recipient would see it (task M5-A8).
 *
 * Needed so a rep, manager or admin can check the exact email: the HTML in a sandboxed iframe
 * (never injected raw), the plain-text copy, the headers and the Message-ID. A message that was
 * not sent yet has no copy; the server answers 409 and the screen says so.
 */
import Link from "next/link";

import SandboxedEmail from "@/components/outbox/SandboxedEmail";
import { formatWhen, statusLabel, stepLabel } from "@/lib/outbox/outbox";
import { useOutboxDetail } from "@/lib/outbox/use-outbox";

/** Renders the email of the queue row with the id given. */
export default function OutboxDetail({
  messageId,
}: Readonly<{ messageId: string }>) {
  const { data, error, loading } = useOutboxDetail(messageId);

  if (loading) return <p aria-live="polite">Loading…</p>;
  if (!data) {
    return (
      <section>
        <p className="notice notice-error" role="alert">
          {error}
        </p>
        <Link className="button button-secondary" href="/outbox">
          Back to the Outbox
        </Link>
      </section>
    );
  }
  return (
    <section>
      <h1>{data.subject ?? "(no subject)"}</h1>
      <p>
        To {data.recipient_name} ({data.recipient_address}) ·{" "}
        {stepLabel(data.step)} · {statusLabel(data.status)} ·{" "}
        {formatWhen(data.sent_at)} · Campaign {data.campaign_name}
      </p>
      {data.would_be_blocked_in_real_mode && (
        <p className="notice notice-info">
          This recipient is not on the test-recipient list, so a real send would
          be blocked.
        </p>
      )}
      <h2>As the recipient sees it</h2>
      <SandboxedEmail html={data.html_body} />
      <h2>Plain text</h2>
      <pre>{data.text_body}</pre>
      <h2>Headers</h2>
      <table className="data-table">
        <tbody>
          <tr>
            <th scope="row">Message-ID</th>
            <td>{data.internet_message_id}</td>
          </tr>
          {Object.entries(data.headers).map(([name, value]) => (
            <tr key={name}>
              <th scope="row">{name}</th>
              <td>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row-actions">
        <Link className="button button-secondary" href="/outbox">
          Back to the Outbox
        </Link>
      </div>
    </section>
  );
}
