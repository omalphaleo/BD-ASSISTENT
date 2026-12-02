/**
 * Readable error messages for the content screens (task M4-A5).
 *
 * Needed so a failed load, save, approve or restore reads the same on every content screen and
 * the wording lives in one tested place. Kept inside `lib/content` (not shared with the quality
 * screens) so the two workstreams do not import each other's helpers. Presentation only: the
 * server decides what is allowed, and its fixed `detail` text is shown when it sends one
 * because it never repeats what the admin typed.
 */

const MESSAGE_FORBIDDEN = "Not permitted: only an admin can change these settings.";
const MESSAGE_NOT_FOUND = "This setting no longer exists. The page was refreshed.";
const MESSAGE_CONFLICT_DEFAULT = "This item is in a state that does not allow that action.";
const MESSAGE_UNREACHABLE = "Cannot reach the server. Please try again later.";
const MESSAGE_GENERIC = "Something went wrong. Please try again.";

/** Reads the server's `detail` (a string, or the `msg` of each validation item), or null. */
export function readDetail(error: unknown): string | null {
  const detail = (error as { detail?: unknown } | null | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item as { msg?: unknown } | null)?.msg)
      .filter((msg): msg is string => typeof msg === "string");
    return messages.length > 0 ? messages.join(" ") : null;
  }
  return null;
}

/**
 * Builds the message shown for a failed call.
 *
 * `status` is the HTTP status, or undefined when no answer arrived at all.
 */
export function describeContentFailure(status: number | undefined, error?: unknown): string {
  if (status === undefined) return MESSAGE_UNREACHABLE;
  // 400 comes from the AI assist route when the instruction is unclear; its fixed message is
  // shown as is (it never repeats what the admin typed).
  if (status === 400) return readDetail(error) ?? MESSAGE_GENERIC;
  if (status === 403) return MESSAGE_FORBIDDEN;
  if (status === 404) return MESSAGE_NOT_FOUND;
  if (status === 409) return readDetail(error) ?? MESSAGE_CONFLICT_DEFAULT;
  if (status === 422) {
    const detail = readDetail(error);
    return detail ? `Not saved: ${detail}` : MESSAGE_GENERIC;
  }
  // 502 and 503 come from the AI assist route; its fixed message says what to do next.
  if (status === 502 || status === 503) return readDetail(error) ?? MESSAGE_GENERIC;
  return MESSAGE_GENERIC;
}
