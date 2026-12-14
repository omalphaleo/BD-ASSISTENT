/**
 * Inline feedback under a sending-limit input: a red error box, an amber warning, or a hint.
 *
 * Needed so the Admin Sending limits form and the campaign settings override show live
 * validation (T-361) in one look. Display only: the text comes from lib/campaigns/setting-rules
 * and the server re-checks every value on save.
 */

/** Red alert box for an unacceptable value; renders nothing when there is no error. */
export function RuleError({
  id,
  message,
}: Readonly<{ id: string; message: string | undefined }>) {
  if (!message) return null;
  return (
    <div id={id} className="field-error-callout" role="alert">
      <span className="field-error-callout-text">{message}</span>
    </div>
  );
}

/** Amber, non-blocking warning (a value the server accepts but that cannot work as intended). */
export function RuleWarning({
  id,
  message,
}: Readonly<{ id: string; message: string | null }>) {
  if (!message) return null;
  return (
    <p id={id} className="notice notice-warning" role="status">
      {message}
    </p>
  );
}

/** The message shown beside Save / Submit while any field has an error. */
export function SaveBlockedNotice({
  message,
}: Readonly<{ message: string }>) {
  return (
    <p className="field-error-callout" role="alert">
      <span className="field-error-callout-text">{message}</span>
    </p>
  );
}
