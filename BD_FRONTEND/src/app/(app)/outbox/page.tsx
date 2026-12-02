/**
 * The Outbox route (task M5-A8; the shell came from B3).
 *
 * Needed so the sending queue is reachable at /outbox, with the filters and page kept in the
 * address bar (for example /outbox?campaign={id}). The page only reads the address and renders
 * the client component; every rule and permission is enforced by the server.
 */
import OutboxList from "@/components/outbox/OutboxList";
import { filtersFromParams } from "@/lib/outbox/outbox";

/** Renders the Outbox list (route search params are a promise in Next.js 16). */
export default async function OutboxPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | undefined>>;
}) {
  return <OutboxList filters={filtersFromParams(await searchParams)} />;
}
