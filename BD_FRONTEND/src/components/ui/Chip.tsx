/**
 * The shared removable Chip (an applied filter or a chosen value).
 *
 * Needed so every removable value is a real button with a clear accessible name, a 32px target
 * and the same look. Clicking it calls onRemove.
 */
import styles from "@/components/ui/ui.module.css";

/** Renders `label ✕` as a button; `removeLabel` is the accessible name (for example "Remove filter CFO"). */
export default function Chip({
  label,
  removeLabel,
  onRemove,
}: Readonly<{ label: string; removeLabel: string; onRemove: () => void }>) {
  return (
    <button type="button" className={styles.chip} aria-label={removeLabel} onClick={onRemove}>
      {label} <span aria-hidden="true">✕</span>
    </button>
  );
}
