/**
 * The shared PageContainer: the width rule for a page.
 *
 * T-233: both widths now fill the content area (the shell supplies the page padding and an
 * ultra-wide safety cap), so a page is never a narrow centred column; the prop is kept so existing
 * callers do not change. The app shell already owns the single page scrollbar.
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
