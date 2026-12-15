/** Helpers for the reply-settings admin screen.

Needed so the screen uses the generated API contract and keeps fixed UI wording outside the
component; validation and authoritative bounds remain on the backend.
*/

export function thresholdWarning(value: number): string | null {
  /** Return the confirmation text for an unusually low or high threshold. */
  if (value < 0.5) return "This low threshold may classify weak replies too confidently.";
  if (value > 0.9) return "This high threshold may send many replies to manual review.";
  return null;
}

export function replySettingsFailure(status: number | undefined): string {
  /** Return a fixed sentence for a reply-settings request failure. */
  if (status === 401 || status === 403) return "You are not allowed to change reply settings.";
  if (status === 409) return "These settings changed or need warning confirmation. Reload and try again.";
  if (status === 422) return "One or more reply settings are invalid.";
  return "Something went wrong. Try again, and tell an admin if it keeps happening.";
}
