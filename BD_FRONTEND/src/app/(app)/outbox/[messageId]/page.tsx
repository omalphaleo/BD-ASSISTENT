/**
 * The Outbox detail route (task M5-A8).
 *
 * Needed so one sent email has its own address, /outbox/{messageId}, that can be linked and
 * reloaded. The page only reads the id and renders the client component; the server decides who
 * may see the message.
 */
import OutboxDetail from "@/components/outbox/OutboxDetail";

/** Renders the email for the id in the address (route params are a promise in Next.js 16). */
export default async function OutboxMessageRoute({
  params,
}: {
  params: Promise<{ messageId: string }>;
}) {
  const { messageId } = await params;
  return <OutboxDetail messageId={messageId} />;
}
