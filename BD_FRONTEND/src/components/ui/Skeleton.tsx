/**
 * The shared Skeleton: grey shimmering bars shown while data loads.
 *
 * Needed so a loading list keeps its shape instead of flashing a bare "Loading…" line. The block
 * is announced once as "Loading" for screen readers; the bars are hidden from them. The shimmer
 * stops when the user prefers reduced motion.
 */
import styles from "@/components/ui/ui.module.css";

/** Renders `lines` bars; `label` is the screen reader text (default "Loading…"). */
export default function Skeleton({
  lines = 6,
  label = "Loading…",
}: Readonly<{ lines?: number; label?: string }>) {
  return (
    <div className={styles.skeletonStack} role="status" aria-live="polite">
      <span className="visually-hidden">{label}</span>
      {Array.from({ length: lines }, (_, index) => (
        <span key={index} className={styles.skeletonLine} aria-hidden="true" />
      ))}
    </div>
  );
}
