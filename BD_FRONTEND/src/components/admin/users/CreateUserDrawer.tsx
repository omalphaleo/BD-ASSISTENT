"use client";

/**
 * The "Add user" pop-up dialog of the admin Users screen (A7).
 *
 * Needed so an admin can invite someone: name, email and role. There is no password field (the
 * server makes a temporary password and emails it, D5) and no mailbox field (T-470: a new user
 * starts with no linked mailbox; mailboxes are assigned on the Mailboxes screen). It sends the
 * form and shows the server's answer or refusal; the rules live on the server.
 */
import { useState, type FormEvent } from "react";

import Button from "@/components/ui/Button";
import Dialog from "@/components/ui/Dialog";
import Select from "@/components/ui/Select";
import TextField from "@/components/ui/TextField";
import { createUserUsersPost, type UserListItemResponse, type UserRole } from "@/lib/admin/api";
import { describeUserFailure, ROLE_LABELS, ROLE_OPTIONS } from "@/lib/admin/users";

/** Renders the dialog; `onCreated` runs with the saved user after the server accepted it. */
export default function CreateUserDrawer({
  onCreated,
  onClose,
}: Readonly<{
  onCreated: (user: UserListItemResponse) => void;
  onClose: () => void;
}>) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<UserRole>("rep");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const result = await createUserUsersPost({
        body: { name: name.trim(), email: email.trim(), role },
      });
      if (result.data) {
        onCreated(result.data);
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
      title="Add user"
      size="compact"
      description="They get an email with a temporary password and must choose their own at first sign-in."
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="create-user-form" loading={busy}>
            Create and send invite
          </Button>
        </>
      }
    >
      <form className="dialog-form-stack" id="create-user-form" onSubmit={(event) => void submit(event)} aria-label="Add user">
        <TextField
          label="Name"
          value={name}
          required
          maxLength={255}
          onChange={(event) => setName(event.target.value)}
        />
        <TextField
          label="Email"
          type="email"
          value={email}
          required
          onChange={(event) => setEmail(event.target.value)}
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
