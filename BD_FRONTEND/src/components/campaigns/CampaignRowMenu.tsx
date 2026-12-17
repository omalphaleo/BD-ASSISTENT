"use client";

/**
 * The "..." menu at the end of a Campaigns list row (T-536).
 *
 * Needed so a row can offer its secondary links (Open campaign, Review emails, Open execution
 * monitor) without crowding the table. It only contains links to existing pages and closes on
 * Escape, on a click elsewhere and after a choice. The list's table container does not clip it on
 * wide screens (see `.camp-page` styles). Holds no rule.
 */
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import ReviewIcon from "@/components/review/ReviewIcons";
import type { RowMenuItem } from "@/lib/campaigns/campaign-list";

/** Renders the button and, when open, the menu of links. */
export default function CampaignRowMenu({
  campaignName,
  items,
}: Readonly<{ campaignName: string; items: readonly RowMenuItem[] }>) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <span className="camp-menu" ref={box}>
      <button
        type="button"
        className="camp-menu-button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`More actions for ${campaignName}`}
        onClick={() => setOpen((current) => !current)}
      >
        <ReviewIcon kind="more" size={18} />
      </button>
      {open && (
        <ul className="camp-menu-list" role="menu" aria-label={`Actions for ${campaignName}`}>
          {items.map((item) => (
            <li key={item.href} role="none">
              <Link role="menuitem" href={item.href} onClick={() => setOpen(false)}>
                {item.label}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </span>
  );
}
