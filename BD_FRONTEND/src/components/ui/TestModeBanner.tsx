/**
 * The shared TestModeBanner: tells the reader that sending is in test mode.
 *
 * Needed wherever sending or sent counts appear, so nobody mistakes mock Outbox numbers for real
 * delivery. It is driven by a value the caller reads from the server (real sending off = test
 * mode); `null` means "not known" and renders nothing, because it must never guess.
 */
import styles from "@/components/ui/ui.module.css";

/** Renders the banner when `testMode` is true; nothing when false or unknown. */
export default function TestModeBanner({ testMode }: Readonly<{ testMode: boolean | null }>) {
  if (!testMode) return null;
  return (
    <p className={styles.testMode} role="status">
      <strong>Test mode:</strong> emails go to the test Outbox and nothing is delivered to leads.
    </p>
  );
}
