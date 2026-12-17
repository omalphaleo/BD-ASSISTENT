"use client";

/**
 * The Mailboxes tab body, one route with two views (tasks T-547, T-548).
 *
 * Needed because a rep and an admin share this tab but see different pages: a rep gets "My
 * mailboxes" (their own connections and approval status); an admin gets "Mailboxes" with their
 * own connection, the approval queue and the master directory of every mailbox. Which parts show
 * is cosmetic; the server enforces each action (own mailboxes need CONNECT_OWN_MAILBOX, the queue
 * and the directory need MANAGE_MAILBOXES). The admin sections reload together through counters.
 */
import { useState } from "react";

import AllMailboxesCard from "@/components/admin/mailboxes/AllMailboxesCard";
import ApprovalsCard from "@/components/admin/mailboxes/ApprovalsCard";
import MailboxesScreen from "@/components/mailboxes/MailboxesScreen";
import { listUsersUsersGet } from "@/lib/admin/api";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import { useCurrentUser } from "@/lib/auth-context";

/** The admin sections under the admin's own mailbox; loads the users once for the owner columns. */
function AdminSections() {
  const users = useAdminLoaded(() => listUsersUsersGet());
  // Bumping a counter remounts that section, which reloads it after a change made elsewhere.
  const [queueVersion, setQueueVersion] = useState(0);
  const [directoryVersion, setDirectoryVersion] = useState(0);
  if (users.loading) return <p aria-live="polite">Loading the mailboxes…</p>;
  if (!users.data) {
    return (
      <p className="notice notice-error" role="alert">
        {users.error}
      </p>
    );
  }
  return (
    <>
      <ApprovalsCard
        key={`queue-${queueVersion}`}
        users={users.data}
        onDecided={() => setDirectoryVersion((count) => count + 1)}
      />
      <AllMailboxesCard
        key={`directory-${directoryVersion}`}
        users={users.data}
        onChanged={() => setQueueVersion((count) => count + 1)}
      />
    </>
  );
}

/** Renders the rep page, or the admin page with its sections. */
export default function MailboxesTab() {
  const isAdmin = useCurrentUser().role === "admin";
  // Refresh remounts the admin sections as well as reloading the own table.
  const [refreshCount, setRefreshCount] = useState(0);
  if (!isAdmin) return <MailboxesScreen connected={false} errorReason={null} variant="rep" />;
  return (
    <MailboxesScreen
      connected={false}
      errorReason={null}
      variant="admin"
      onRefresh={() => setRefreshCount((count) => count + 1)}
    >
      <AdminSections key={refreshCount} />
    </MailboxesScreen>
  );
}
