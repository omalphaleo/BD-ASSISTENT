/**
 * The shared icon-only button; the accessible name is required and doubles as the tooltip.
 *
 * Needed for compact actions (remove, close, clear) that show only an icon but must still be
 * reachable by keyboard, named for screen readers and explained by a tooltip that also opens on
 * keyboard focus. Same height scale as Button.
 */
import type { ComponentProps, ReactNode } from "react";

import Tooltip from "@/components/ui/Tooltip";
import type { ControlSize } from "@/components/ui/Button";
import styles from "@/components/ui/ui.module.css";

type Props = Readonly<
  Omit<ComponentProps<"button">, "aria-label"> & {
    /** What the button does, for screen readers and the tooltip. */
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
    <Tooltip text={label}>
      <button
        {...rest}
        type={type}
        aria-label={label}
        className={`${styles.iconButton} ${size === "sm" ? styles.sizeSm : ""} ${className ?? ""}`.trim()}
      >
        {children}
      </button>
    </Tooltip>
  );
}
