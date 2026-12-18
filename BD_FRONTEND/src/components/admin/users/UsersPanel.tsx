"use client";

/**
 * The admin Users screen (A7): who has an account, their onboarding status and the actions on it.
 *
 * Needed so an admin can invite people, see who is still on a temporary password or whose invite
 * lapsed, fix names and roles, deactivate or reactivate accounts, and re-send an invite or reset
 * a password. Every action asks the server, which enforces the rules and permissions (this
 * screen only hides buttons that cannot work, such as actions on your own row); a refusal is
 * shown as the server's sentence. Resend and reset ask for confirmation first, because they end
 * the person's current sessions. No password is ever displayed here.
 */
import { useState } from "react";

import CreateUserDrawer from "@/components/admin/users/CreateUserDrawer";
import EditUserDialog from "@/components/admin/users/EditUserDialog";
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import { useToast } from "@/components/ui/Toast";
import {
  deactivateUserUsersUserIdDeactivatePost,
  listUsersUsersGet,
  reactivateUserUsersUserIdReactivatePost,
  resendInviteUsersUserIdResendInvitePost,
  type UserListItemResponse,
} from "@/lib/admin/api";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import {
  describeUserFailure,
  resendActionLabel,
  ROLE_LABELS,
  STATUS_PRESENTATION,
} from "@/lib/admin/users";
import { useOptionalCurrentUser } from "@/lib/auth-context";

type Pending =
  | { kind: "deactivate"; user: UserListItemResponse }
  | { kind: "resend"; user: UserListItemResponse }
  | null;

/** Renders the user table with its create, edit and confirm dialogs. */
export default function UsersPanel() {
  const notify = useToast();
  const me = useOptionalCurrentUser();
  const users = useAdminLoaded(() => listUsersUsersGet());
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<UserListItemResponse | null>(null);
  const [pending, setPending] = useState<Pending>(null);
  const [busy, setBusy] = useState(false);

  if (users.loading) return <p aria-live="polite">Loading the users…</p>;
  if (!users.data) {
    // Keep "Add user" reachable when the list cannot load; the server still enforces permission.
    return (
      <section className="admin-panel-stack" aria-label="Users">
        <div className="card ui-table-card">
          <div className="campaign-card-head">
            <h2 className="campaign-card-title">Users</h2>
            <Button variant="primary" onClick={() => setCreating(true)}>
              Add user
            </Button>
          </div>
          <p className="notice notice-error" role="alert">
            {users.error}
          </p>
        </div>
        {creating && (
          <CreateUserDrawer
            onClose={() => setCreating(false)}
            onCreated={(created) => {
              setCreating(false);
              notify(`An invite was emailed to ${created.email}.`, "success");
              users.reload();
            }}
          />
        )}
      </section>
    );
  }

  /** Runs one action; success toasts and reloads the list, a refusal toasts the server's sentence. */
  async function run(
    call: () => Promise<{ data?: unknown; error?: unknown; response?: Response }>,
    success: string,
  ) {
    setBusy(true);
    try {
      const result = await call();
      if (result.data !== undefined || result.response?.ok) {
        notify(success, "success");
        users.reload();
      } else {
        notify(describeUserFailure(result.response?.status, result.error), "error");
      }
    } catch {
      notify(describeUserFailure(undefined, undefined), "error");
    }
    setBusy(false);
    setPending(null);
  }

  function confirmPending() {
    if (!pending) return;
    const target = pending.user;
    if (pending.kind === "deactivate") {
      void run(
        () => deactivateUserUsersUserIdDeactivatePost({ path: { user_id: target.id } }),
        `${target.email} was deactivated.`,
      );
    } else {
      void run(
        () => resendInviteUsersUserIdResendInvitePost({ path: { user_id: target.id } }),
        `A new temporary password was emailed to ${target.email}.`,
      );
    }
  }

  const rows = users.data;

  return (
    <section className="admin-panel-stack" aria-label="Users">
      <div className="card ui-table-card">
        <div className="campaign-card-head">
          <h2 className="campaign-card-title">Users</h2>
          <Button variant="primary" onClick={() => setCreating(true)}>
            Add user
          </Button>
        </div>
        <div className="campaign-table-scroll">
          <table className="data-table ui-data-table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Email</th>
                <th scope="col">Role</th>
                <th scope="col">Status</th>
                <th scope="col">Mailbox</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td colSpan={6}>No users yet.</td>
                </tr>
              )}
              {rows.map((user) => {
                const presentation = STATUS_PRESENTATION[user.status];
                const isMe = me?.id === user.id;
                return (
                  <tr key={user.id}>
                    <td className="campaign-cell-primary">{user.name ?? "—"}</td>
                    <td>{user.email}</td>
                    <td>{ROLE_LABELS[user.role]}</td>
                    <td>
                      <Badge tone={presentation.tone}>{presentation.label}</Badge>
                    </td>
                    <td>{user.mailboxes.length > 0 ? user.mailboxes.join(", ") : "—"}</td>
                    <td>
                      <div className="row-actions">
                        <Button size="sm" disabled={busy} onClick={() => setEditing(user)}>
                          Edit
                        </Button>
                        {user.is_active && !isMe && (
                          <Button
                            size="sm"
                            disabled={busy}
                            onClick={() => setPending({ kind: "resend", user })}
                          >
                            {resendActionLabel(user.status)}
                          </Button>
                        )}
                        {user.is_active && !isMe && (
                          <Button
                            size="sm"
                            disabled={busy}
                            onClick={() => setPending({ kind: "deactivate", user })}
                          >
                            Deactivate
                          </Button>
                        )}
                        {!user.is_active && (
                          <Button
                            size="sm"
                            disabled={busy}
                            onClick={() =>
                              void run(
                                () =>
                                  reactivateUserUsersUserIdReactivatePost({
                                    path: { user_id: user.id },
                                  }),
                                `${user.email} was reactivated.`,
                              )
                            }
                          >
                            Reactivate
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {creating && (
        <CreateUserDrawer
          onClose={() => setCreating(false)}
          onCreated={(created) => {
            setCreating(false);
            notify(`An invite was emailed to ${created.email}.`, "success");
            users.reload();
          }}
        />
      )}
      {editing && (
        <EditUserDialog
          user={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            notify("The user was updated.", "success");
            users.reload();
          }}
        />
      )}
      {pending?.kind === "deactivate" && (
        <ConfirmDialog
          title="Deactivate user"
          confirmLabel="Deactivate"
          busy={busy}
          onConfirm={confirmPending}
          onCancel={() => setPending(null)}
        >
          {pending.user.email} will be signed out and will not be able to sign in until you
          reactivate them.
        </ConfirmDialog>
      )}
      {pending?.kind === "resend" && (
        <ConfirmDialog
          title={resendActionLabel(pending.user.status)}
          confirmLabel={resendActionLabel(pending.user.status)}
          tone="warning"
          busy={busy}
          onConfirm={confirmPending}
          onCancel={() => setPending(null)}
        >
          {pending.user.email} will get a new temporary password by email and must choose their own
          password at the next sign-in. Their current sessions end now, and the old password stops
          working.
        </ConfirmDialog>
      )}
    </section>
  );
}
