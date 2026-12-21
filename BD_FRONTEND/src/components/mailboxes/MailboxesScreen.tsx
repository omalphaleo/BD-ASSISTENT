"use client";

/**
 * The own-Mailboxes screen: the rep view at /mailboxes and the top of the admin view (M7-B5, T-548).
 *
 * Needed so each Rep or Admin can connect, see and disconnect their own Outlook mailbox without
 * an admin. It shows the server's status for each mailbox ("Pending Approval", not an error),
 * starts the Microsoft sign-in, shows the result of the return (`?connected=1` or
 * `?error=<reason>`, then cleans the address bar) and asks before a disconnect. The `admin`
 * variant titles the page "Mailboxes", shows the table as the "My Admin Mailbox" section and
 * renders `children` (the approval queue and the master directory) below it. Contains no business
 * rules; a non-admin user sees the own-mailbox view (M7-D14).
 */
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import ConnectResultBanner, { type ConnectResult } from "@/components/mailboxes/ConnectResultBanner";
import MicrosoftLogo from "@/components/mailboxes/MicrosoftLogo";
import OwnMailboxTable from "@/components/mailboxes/OwnMailboxTable";
import Button from "@/components/ui/Button";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import EmptyState from "@/components/ui/EmptyState";
import ErrorState from "@/components/ui/ErrorState";
import PageHeader from "@/components/ui/PageHeader";
import { useCurrentUser } from "@/lib/auth-context";
import {
  describeReturnReason,
  disconnectTitle,
  disconnectWarning,
  MAILBOX_ROLES,
} from "@/lib/mailboxes/mailboxes";
import type { OwnConnectionResponse } from "@/lib/mailboxes/api";
import { disconnectMailbox, makePrimaryMailbox, startConnect, useOwnMailboxes } from "@/lib/mailboxes/use-mailboxes";

const MAILBOXES_PATH = "/mailboxes";
const INFO_NOTICE = "Connected mailboxes require Admin approval before they can be used in outbound campaigns.";

/** Which design to draw: the rep page, or the admin page whose own mailbox is its first section. */
export type MailboxesVariant = "rep" | "admin";

/** The page body. `connected` and `errorReason` come from the callback's query string. */
export default function MailboxesScreen({
  connected,
  errorReason,
  variant = "rep",
  onRefresh,
  hideTitle = false,
  children,
}: Readonly<{
  connected: boolean;
  errorReason: string | null;
  variant?: MailboxesVariant;
  /** Called when Refresh is pressed, so the admin sections below reload too. */
  onRefresh?: () => void;
  /** True inside the Settings tabs, where the breadcrumb is the page heading (no h1 here). */
  hideTitle?: boolean;
  /** Admin sections shown under the own mailbox (approval queue, all mailboxes). */
  children?: ReactNode;
}>) {
  const user = useCurrentUser();
  const router = useRouter();
  const isAdminView = variant === "admin";
  const allowed = MAILBOX_ROLES.includes(user.role);
  const mailboxes = useOwnMailboxes(allowed);
  const [banner, setBanner] = useState<ConnectResult | null>(() => {
    if (errorReason) return { kind: "error", text: describeReturnReason(errorReason) };
    if (connected) return { kind: "success", text: "Outlook connected." };
    return null;
  });
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<OwnConnectionResponse | null>(null);
  const [rows, setRows] = useState<Record<string, OwnConnectionResponse>>({});

  // Remove ?connected / ?error so a reload does not show the banner again.
  const hadReturn = connected || errorReason !== null;
  useEffect(() => {
    if (hadReturn) router.replace(MAILBOXES_PATH);
  }, [hadReturn, router]);

  if (!allowed) {
    return (
      <>
        <PageHeader title="My mailboxes" />
        <EmptyState title="Not available for your role" description="Mailboxes are connected by reps and admins." />
      </>
    );
  }

  async function connect() {
    setBusy(true);
    setBanner(null);
    const result = await startConnect();
    // On success the browser is already leaving for Microsoft; keep the button disabled.
    if (!result.ok) {
      setBanner({ kind: "error", text: result.error });
      setBusy(false);
    }
  }

  async function makePrimary(item: OwnConnectionResponse) {
    setBusy(true);
    setBanner(null);
    const result = await makePrimaryMailbox(item.mailbox_id);
    if (result.ok) {
      setBanner({ kind: "success", text: `${item.address} is now your primary mailbox.` });
      // The old primary row changes too, so reload the whole list.
      setRows({});
      mailboxes.reload();
      onRefresh?.();
    } else {
      setBanner({ kind: "error", text: result.error });
    }
    setBusy(false);
  }

  async function confirmDisconnect() {
    if (!pending) return;
    setBusy(true);
    const result = await disconnectMailbox(pending.mailbox_id);
    if (result.ok && result.row) {
      const row = result.row;
      setRows((current) => ({ ...current, [row.mailbox_id]: row }));
      setBanner({ kind: "success", text: `${pending.address} was disconnected.` });
      // The admin tables below list this mailbox too.
      onRefresh?.();
    } else if (!result.ok) {
      setBanner({ kind: "error", text: result.error });
    }
    setPending(null);
    setBusy(false);
  }

  // A disconnect answer replaces the listed row until the next reload.
  // A mailbox row with no Microsoft connection (added by hand or seeded, often with the login
  // address) is not a connected mailbox, so it is not listed: the user may send from a different
  // address than the one they sign in with (T-550). A disconnected one drops out the same way.
  const items =
    mailboxes.items
      ?.map((item) => rows[item.mailbox_id] ?? item)
      .filter((item) => item.connection_status !== "not_connected") ?? null;

  function refresh() {
    setRows({});
    mailboxes.reload();
    onRefresh?.();
  }

  const ownerLabel = isAdminView
    ? `${user.email.split("@")[0]} (Admin)`
    : user.email.split("@")[0];
  const table =
    items && items.length > 0 ? (
      <OwnMailboxTable
        items={items}
        ownerLabel={ownerLabel}
        busy={busy}
        addressHeader={isAdminView ? "Mailbox" : "Email address"}
        disconnectStyle={isAdminView ? "button" : "link"}
        onConnect={connect}
        onDisconnect={setPending}
        onMakePrimary={makePrimary}
      />
    ) : null;
  const status = (
    <>
      {mailboxes.loading && !items && <p aria-live="polite">Loading your mailboxes…</p>}
      {mailboxes.error && !items && <ErrorState message={mailboxes.error} onRetry={refresh} />}
      {mailboxes.error && items && (
        <p className="notice notice-error" role="alert">
          {mailboxes.error}
        </p>
      )}
      {items && items.length === 0 && (
        <EmptyState
          title="No mailbox connected yet"
          description="Use the Connect button above to sign in with Microsoft."
        />
      )}
      {table}
    </>
  );

  return (
    <>
      <PageHeader
        title={hideTitle ? undefined : isAdminView ? "Mailboxes" : "My mailboxes"}
        description={
          isAdminView
            ? "Manage connected mailboxes and approve connection requests."
            : "Connect your own mailbox and see its approval status."
        }
        actions={
          <>
            <Button variant="secondary" onClick={refresh} disabled={mailboxes.loading}>
              Refresh
            </Button>{" "}
            <Button variant="primary" disabled={busy} onClick={connect}>
              <MicrosoftLogo />
              {isAdminView ? "Connect Admin Mailbox" : "Connect Outlook Mailbox"}
            </Button>
          </>
        }
      />
      {banner && <ConnectResultBanner result={banner} />}
      {isAdminView ? (
        <>
          <section aria-label="My Admin Mailbox">
            <h2>My Admin Mailbox</h2>
            <div className="card ui-table-card">
              {status}
            </div>
          </section>
          {children}
        </>
      ) : (
        <div className="card ui-table-card">
          {status}
          <p className="notice notice-info" role="note">
            {INFO_NOTICE}
          </p>
        </div>
      )}
      {pending && (
        <ConfirmDialog
          title={disconnectTitle(pending.address)}
          confirmLabel="Disconnect"
          busy={busy}
          onConfirm={confirmDisconnect}
          onCancel={() => setPending(null)}
        >
          {disconnectWarning(pending, user.role)}
        </ConfirmDialog>
      )}
    </>
  );
}
