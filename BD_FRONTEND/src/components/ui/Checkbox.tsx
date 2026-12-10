/**
 * The shared checkbox with its visible text.
 *
 * Needed so a tick box and its label are one clickable 32px-high target. The box itself is drawn
 * by the shared checkbox rule in globals.css (size, border, checked and focus states).
 */
import type { InputHTMLAttributes, ReactNode } from "react";

import styles from "@/components/ui/ui.module.css";

type Props = Readonly<
  Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & { children: ReactNode }
>;

/** Renders `<label><input type="checkbox"> text</label>`. */
export default function Checkbox({ children, className, ...rest }: Props) {
  return (
    <label className={`${styles.checkbox} ${className ?? ""}`.trim()}>
      <input {...rest} type="checkbox" />
      <span>{children}</span>
    </label>
  );
}
