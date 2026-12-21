"use client";

/**
 * The Mailboxes tab body, one route with two views (tasks T-547, T-548).
 *
 * Needed because a rep and an admin share this tab but see different pages: a rep gets "My
 * mailboxes" (their own connections and approval status); an admin gets "Mailboxes" with their
 * own connection and one directory of every mailbox whose status tabs include the approval
 * requests (T-612). Which parts show is cosmetic; the server enforces each action (own mailboxes
 * need CONNECT_OWN_MAILBOX, the directory and its decisions need MANAGE_MAILBOXES).
 */
import { useState } from "react";

import AllMailboxesCard from "@/components/admin/mailboxes/AllMailboxesCard";
import MailboxesScreen from "@/components/mailboxes/MailboxesScreen";
import { listUsersUsersGet } from "@/lib/admin/api";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import { useCurrentUser } from "@/lib/auth-context";

/** The admin sections under the admin's own mailbox; loads the users once for the owner columns. */
function AdminSections() {
  const users = useAdminLoaded(() => listUsersUsersGet());
  if (users.loading) return <p aria-live="polite">Loading the mailboxes…</p>;
  if (!users.data) {
    return (
      <p className="notice notice-error" role="alert">
        {users.error}
      </p>
    );
  }
  // One table with status tabs (T-612): approvals live inside the directory, so nothing to sync.
  return <AllMailboxesCard users={users.data} />;
}

/** Renders the rep page, or the admin page with its sections. */
export default function MailboxesTab() {
  const isAdmin = useCurrentUser().role === "admin";
  // Refresh remounts the admin sections as well as reloading the own table.
  const [refreshCount, setRefreshCount] = useState(0);
  if (!isAdmin) return <MailboxesScreen connected={false} errorReason={null} variant="rep" hideTitle />;
  return (
    <MailboxesScreen
      connected={false}
      errorReason={null}
      variant="admin"
      hideTitle
      onRefresh={() => setRefreshCount((count) => count + 1)}
    >
      <AdminSections key={refreshCount} />
    </MailboxesScreen>
  );
}
