/**
 * The own-Mailboxes route (task M7-B5; the shell came from B3).
 *
 * Needed so a Rep or Admin can connect their Outlook mailbox at /mailboxes, and so the backend
 * callback has a page to redirect to (`?connected=1` or `?error=<reason>`, M7-D11). The page only
 * reads the address and renders the client component; every rule and permission is on the server.
 */
import MailboxesScreen from "@/components/mailboxes/MailboxesScreen";
import { CONNECTED_PARAM, ERROR_PARAM } from "@/lib/mailboxes/mailboxes";

/** Renders the Mailboxes screen (route search params are a promise in Next.js 16). */
export default async function MailboxesPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const error = params[ERROR_PARAM];
  return (
    <MailboxesScreen
      connected={params[CONNECTED_PARAM] === "1"}
      errorReason={typeof error === "string" && error !== "" ? error : null}
    />
  );
}
