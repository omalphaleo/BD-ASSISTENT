/**
 * The login page's soft blue background (blobs and a wave), drawn behind every signed-in page.
 *
 * Needed so the app and the login screen feel like one product. It is decoration only: fixed to
 * the window, drawn BEHIND all content (z-index -1, never above a button, field or table) and
 * transparent to the pointer. It holds no state and calls no API; AppShell renders it once.
 */
import styles from "./app-backdrop.module.css";

/** Renders the decorative background; hidden from assistive technology. */
export default function AppBackdrop() {
  return (
    <div className={styles.backdrop} aria-hidden="true">
      <span className={`${styles.blob} ${styles.blobTopLeft}`} />
      <span className={`${styles.blob} ${styles.blobTopRight}`} />
      <span className={`${styles.blob} ${styles.blobBottomRight}`} />
      <svg className={styles.wave} viewBox="0 0 800 260" preserveAspectRatio="none" focusable="false">
        <defs>
          <linearGradient id="app-wave" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor="#d9e8fb" stopOpacity="0.85" />
            <stop offset="1" stopColor="#e9f1fc" stopOpacity="0.1" />
          </linearGradient>
        </defs>
        <path d="M0 90C140 30 260 150 420 120S690 40 800 90V260H0Z" fill="url(#app-wave)" />
      </svg>
    </div>
  );
}
