/**
 * A link that looks like a Button (same variants and sizes).
 *
 * Needed because many actions are navigation ("New campaign", "Back to the Outbox"): they must be
 * real links for keyboard and screen reader users but share the button hierarchy and height scale.
 */
import Link from "next/link";
import type { ComponentProps } from "react";

import { buttonClass, type ButtonVariant, type ControlSize } from "@/components/ui/Button";

type Props = Readonly<
  ComponentProps<typeof Link> & { variant?: ButtonVariant; size?: ControlSize }
>;

/** Renders a Next.js `<Link>` with the button look. */
export default function ButtonLink({ variant = "secondary", size = "md", className, ...rest }: Props) {
  return <Link {...rest} className={`${buttonClass(variant, size)} ${className ?? ""}`.trim()} />;
}
