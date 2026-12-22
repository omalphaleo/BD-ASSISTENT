/**
 * The one sort indicator for table headers: a 12px SVG with an up and a down triangle.
 *
 * Needed because text arrows (up/down characters) can render as coloured emoji on some Windows
 * systems and have a different width in every font. DataTable uses it for every sortable column.
 * It draws in the header text colour (white on the navy band); the active direction is solid and
 * the other triangle is dimmed, and an unsorted column shows both dimmed. Decorative only
 * (aria-hidden): the column's `aria-sort` and label carry the meaning.
 */
import styles from "@/components/ui/ui.module.css";

export type SortDirection = "asc" | "desc";

/** Renders the sort icon for `direction` (null = the column is not the sorted one). */
export default function SortIcon({ direction }: Readonly<{ direction: SortDirection | null }>) {
  return (
    <svg className={styles.sortIcon} viewBox="0 0 12 12" aria-hidden="true" focusable="false">
      <path
        d="M6 1.5 9.5 5.5h-7Z"
        fill="currentColor"
        opacity={direction === "asc" ? 1 : direction === "desc" ? 0.3 : 0.55}
      />
      <path
        d="M6 10.5 2.5 6.5h7Z"
        fill="currentColor"
        opacity={direction === "desc" ? 1 : direction === "asc" ? 0.3 : 0.55}
      />
    </svg>
  );
}
