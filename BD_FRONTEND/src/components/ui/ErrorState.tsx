/**
 * The shared ErrorState: a plain-language failure message with a Retry button.
 *
 * Needed so a failed load never leaves an empty screen or a raw error: it says what failed, is
 * announced to screen readers (role="alert") and offers Retry. It never shows stack traces; the
 * caller passes an already-friendly message.
 */
import Button from "@/components/ui/Button";
import styles from "@/components/ui/ui.module.css";

/** Renders the message; `onRetry` re-runs the failed load. */
export default function ErrorState({
  title = "Something went wrong",
  message,
  onRetry,
}: Readonly<{ title?: string; message?: string; onRetry?: () => void }>) {
  return (
    <div className={styles.errorState} role="alert">
      <p className={styles.errorStateTitle}>{title}</p>
      {message && <p className={styles.emptyText}>{message}</p>}
      {onRetry && (
        <Button variant="secondary" onClick={onRetry}>
          Retry
        </Button>
      )}
    </div>
  );
}
