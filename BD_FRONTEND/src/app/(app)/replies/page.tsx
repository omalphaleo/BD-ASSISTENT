/**
 * The Replies route (task M6-B6; the shell came from M6-A0).
 *
 * Needed so the replies list is reachable at /replies, with the filters and page kept in the
 * address bar (for example /replies?status=open). The page only reads the address and renders
 * the client component; every rule and permission is enforced by the server.
 */
import ReplyList from "@/components/replies/ReplyList";
import { filtersFromParams } from "@/lib/replies/replies";

/** Renders the Replies list (route search params are a promise in Next.js 16). */
export default async function RepliesPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | undefined>>;
}) {
  return <ReplyList filters={filtersFromParams(await searchParams)} />;
}
