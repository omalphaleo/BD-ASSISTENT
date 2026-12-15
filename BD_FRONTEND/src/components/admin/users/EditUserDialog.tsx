"use client";

/**
 * The "Edit user" dialog of the admin Users screen (A7).
 *
 * Needed so an admin can fix a name or change a role (D10). Only the fields that changed are
 * sent. Email and mailbox are not edited here: email is the sign-in identity, and mailbox
 * hand-over stays on the Mailboxes screen. The server refuses unsafe role changes (your own role,
 * the last admin) and this dialog shows that sentence.
 */
import { useState, type FormEvent } from "react";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import Select from "@/components/ui/Select";
import TextField from "@/components/ui/TextField";
import {
  updateUserUsersUserIdPatch,
  type UserListItemResponse,
  type UserRole,
} from "@/lib/admin/api";
import { describeUserFailure, ROLE_LABELS, ROLE_OPTIONS } from "@/lib/admin/users";

/** Renders the dialog for `user`; `onSaved` runs after the server accepted the change. */
export default function EditUserDialog({
  user,
  onSaved,
  onClose,
}: Readonly<{ user: UserListItemResponse; onSaved: () => void; onClose: () => void }>) {
  const [name, setName] = useState(user.name ?? "");
  const [role, setRole] = useState<UserRole>(user.role);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    const trimmed = name.trim();
    // Send only what changed; the server refuses an empty change.
    const body: { name?: string; role?: UserRole } = {};
    if (trimmed !== (user.name ?? "")) body.name = trimmed;
    if (role !== user.role) body.role = role;
    if (Object.keys(body).length === 0) {
      onClose();
      return;
    }
    setBusy(true);
    try {
      const result = await updateUserUsersUserIdPatch({ path: { user_id: user.id }, body });
      if (result.data) {
        onSaved();
        return;
      }
      setError(describeUserFailure(result.response?.status, result.error));
    } catch {
      setError(describeUserFailure(undefined, undefined));
    }
    setBusy(false);
  }

  return (
    <Dialog
      title="Edit user"
      description={user.email}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="edit-user-form" loading={busy}>
            Save
          </Button>
        </>
      }
    >
      <form id="edit-user-form" onSubmit={(event) => void submit(event)} aria-label="Edit user">
        <TextField
          label="Name"
          value={name}
          required
          maxLength={255}
          onChange={(event) => setName(event.target.value)}
        />
        <Select label="Role" value={role} onChange={(event) => setRole(event.target.value as UserRole)}>
          {ROLE_OPTIONS.map((option) => (
            <option key={option} value={option}>
              {ROLE_LABELS[option]}
            </option>
          ))}
        </Select>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
      </form>
    </Dialog>
  );
}
