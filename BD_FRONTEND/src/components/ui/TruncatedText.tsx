"use client";

/**
 * The shared TruncatedText: one line of text that ends in an ellipsis and shows the full value in
 * a tooltip on hover and on keyboard focus.
 *
 * Needed for table cells and cards where long values (names, emails, titles) must not wrap. It is
 * focusable only when the text is really cut off, so it adds no useless tab stops.
 */
import Link from "next/link";
import { useLayoutEffect, useRef, useState, type Ref } from "react";

import Tooltip from "@/components/ui/Tooltip";
import styles from "@/components/ui/ui.module.css";

/**
 * Renders `text` on one line; the tooltip and tab stop exist only while it is truncated. With
 * `href` the text is a link (already focusable, so it adds no extra tab stop).
 */
export default function TruncatedText({
  text,
  href,
  className,
}: Readonly<{ text: string; href?: string; className?: string }>) {
  const ref = useRef<HTMLElement>(null);
  const [truncated, setTruncated] = useState(false);

  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => setTruncated(element.scrollWidth > element.clientWidth);
    measure();
    // The column can be resized by the window, so measure again when the box changes size.
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [text]);

  const classes = `${styles.truncated} ${className ?? ""}`.trim();
  return (
    <Tooltip text={text} disabled={!truncated}>
      {href ? (
        <Link ref={ref as Ref<HTMLAnchorElement>} href={href} className={classes}>
          {text}
        </Link>
      ) : (
        <span ref={ref as Ref<HTMLSpanElement>} className={classes} tabIndex={truncated ? 0 : undefined}>
          {text}
        </span>
      )}
    </Tooltip>
  );
}
