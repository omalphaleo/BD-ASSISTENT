/**
 * One-line success or error message used by every content screen (task M4-A5).
 *
 * Needed so the screens show results the same way (errors announced as alerts, successes as
 * status messages) without repeating the markup. Holds no logic.
 */

/** A message to show: its kind decides the style and how assistive technology announces it. */
export type NoticeMessage = Readonly<{ kind: "success" | "error"; text: string }>;

/** Renders the message, or nothing when there is none. */
export default function Notice({
  message,
  onClose,
}: Readonly<{ message: NoticeMessage | null; onClose?: () => void }>) {
  if (!message) return null;
  return (
    <p
      className={`notice notice-${message.kind}`}
      role={message.kind === "error" ? "alert" : "status"}
    >
      <span>{message.text}</span>
      {message.kind === "success" && onClose && (
        <button className="notice-close" type="button" aria-label="Dismiss notification" onClick={onClose}>
          ×
        </button>
      )}
    </p>
  );
}
