/**
 * The shared PageContainer: the width rule for a page.
 *
 * Needed so every page follows one of two layouts: "content" (dashboard, detail and form pages,
 * centred, at most 1200px) or "wide" (table-heavy pages, full width with 24px side padding). The
 * app shell already owns the single page scrollbar; this only sets width and padding.
 */
import type { ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

/** Renders `children` inside the chosen width. */
export default function PageContainer({
  width = "content",
  children,
}: Readonly<{ width?: "content" | "wide"; children: ReactNode }>) {
  return <div className={width === "wide" ? styles.containerWide : styles.containerContent}>{children}</div>;
}
