/**
 * The shared icon-only button; the accessible name is required.
 *
 * Needed for compact actions (remove, close, clear) that show only an icon but must still be
 * reachable by keyboard and named for screen readers. Same height scale as Button.
 */
import type { ComponentProps, ReactNode } from "react";

import type { ControlSize } from "@/components/ui/Button";
import styles from "@/components/ui/ui.module.css";

type Props = Readonly<
  Omit<ComponentProps<"button">, "aria-label"> & {
    /** What the button does, for screen readers and the hover tooltip. */
    label: string;
    size?: ControlSize;
    children: ReactNode;
  }
>;

/** Renders a square `<button>` holding an icon (an svg with aria-hidden). */
export default function IconButton({
  label,
  size = "md",
  type = "button",
  children,
  className,
  ...rest
}: Props) {
  return (
    <button
      {...rest}
      type={type}
      aria-label={label}
      title={label}
      className={`${styles.iconButton} ${size === "sm" ? styles.sizeSm : ""} ${className ?? ""}`.trim()}
    >
      {children}
    </button>
  );
}
