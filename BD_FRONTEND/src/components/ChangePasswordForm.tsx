"use client";

/**
 * The forced "choose a new password" form shown after a first login with a temporary password (A7).
 *
 * Needed so an invited user can replace the emailed temporary password before using the app: the
 * backend refuses every other call until they do. It calls the generated change-password function
 * and then enters the app. The server checks the current password and the 12 to 1024 character
 * rule (D8); the only check here is that the two new-password boxes match, so a typo is caught
 * before sending. Passwords are never stored, logged or shown.
 */
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { changePasswordAuthChangePasswordPost } from "@/lib/api-client";

const AFTER_CHANGE_PATH = "/leads";
const MIN_PASSWORD_LENGTH = 12; // mirrors the server rule (D8) for the hint only; the server decides
const MESSAGE_MISMATCH = "The two new passwords do not match.";
const MESSAGE_UNREACHABLE = "Cannot reach the server. Please try again later.";
const MESSAGE_GENERIC = "The password could not be changed. Please try again.";

/** Renders the form; on success moves into the app. */
export default function ChangePasswordForm() {
  const router = useRouter();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (next !== confirm) {
      setError(MESSAGE_MISMATCH);
      return;
    }
    setSubmitting(true);
    let result: Awaited<ReturnType<typeof changePasswordAuthChangePasswordPost>>;
    try {
      result = await changePasswordAuthChangePasswordPost({
        body: { current_password: current, new_password: next },
      });
    } catch {
      setSubmitting(false);
      setError(MESSAGE_UNREACHABLE);
      return;
    }
    setSubmitting(false);

    if (result.response?.ok) {
      // refresh: re-run the server layout, which now sees the flag cleared.
      router.replace(AFTER_CHANGE_PATH);
      router.refresh();
      return;
    }

    const status = result.response?.status;
    const detail = result.error?.detail;
    if (status === 400 && typeof detail === "string") {
      setError(detail); // the server's own sentence: wrong current password, or same as before
    } else if (status === 422) {
      const items = Array.isArray(detail) ? detail : [];
      setError(items.map((item) => item.msg).join(" ") || MESSAGE_GENERIC);
    } else if (status === undefined) {
      setError(MESSAGE_UNREACHABLE);
    } else {
      setError(MESSAGE_GENERIC);
    }
  }

  return (
    <form className="auth-card" onSubmit={handleSubmit} aria-label="Choose a new password">
      <div className="auth-brand">
        <h1>Choose a new password</h1>
        <p className="auth-tagline">
          Enter the temporary password from your invite email, then pick your own.
        </p>
      </div>
      <label className="field">
        <span>Temporary password</span>
        <input
          type="password"
          name="current-password"
          autoComplete="current-password"
          required
          value={current}
          onChange={(event) => setCurrent(event.target.value)}
        />
      </label>
      <label className="field">
        <span>New password</span>
        <input
          type="password"
          name="new-password"
          autoComplete="new-password"
          required
          minLength={MIN_PASSWORD_LENGTH}
          value={next}
          onChange={(event) => setNext(event.target.value)}
        />
        <small>At least {MIN_PASSWORD_LENGTH} characters.</small>
      </label>
      <label className="field">
        <span>Confirm new password</span>
        <input
          type="password"
          name="confirm-password"
          autoComplete="new-password"
          required
          value={confirm}
          onChange={(event) => setConfirm(event.target.value)}
        />
      </label>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <button className="button button-block" type="submit" disabled={submitting}>
        {submitting ? "Saving…" : "Save new password"}
      </button>
    </form>
  );
}
