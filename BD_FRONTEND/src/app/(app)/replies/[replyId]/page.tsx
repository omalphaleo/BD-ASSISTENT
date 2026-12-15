/**
 * The reply detail route (task M6-B6).
 *
 * Needed so one reply has its own address, /replies/{replyId}, that bell alerts and dashboard
 * tiles can link to and that survives a reload. The page only reads the id and renders the client
 * component; the server decides who may see the reply.
 */
import ReplyDetail from "@/components/replies/ReplyDetail";

/** Renders the reply for the id in the address (route params are a promise in Next.js 16). */
export default async function ReplyRoute({ params }: { params: Promise<{ replyId: string }> }) {
  const { replyId } = await params;
  return <ReplyDetail replyId={replyId} />;
}
