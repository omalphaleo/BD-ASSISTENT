"use client";

/**
 * The header bell: unread badge and a dropdown of the latest alerts (task M5-A10, decision 4).
 *
 * Needed so a rep notices a failed send without opening the Outbox. The count loads with the
 * page, reloads after navigation and whenever the dropdown opens; there is no polling. Clicking
 * an alert marks it read and follows its link; "Mark all as read" clears the list. The server
 * returns only the signed-in user's own alerts and holds the read state; this component decides
 * nothing. A failed load shows a plain bell, never a blocking error.
 */
import { useRouter, usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import {
  listNotificationsNotificationsGet,
  markAllReadNotificationsReadAllPost,
  markNotificationReadNotificationsNotificationIdReadPost,
  type NotificationItem,
} from "@/lib/dashboard/api";
import { badgeText, bellLabel } from "@/lib/dashboard/dashboard";
import { useDashboardLoaded } from "@/lib/dashboard/use-dashboard";
import { formatWhen } from "@/lib/outbox/outbox";

/** Renders the bell button and, when open, the list of alerts. */
export default function NotificationBell() {
  const router = useRouter();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  // Reloaded on every navigation (the key changes with the path) and after each action.
  const { data, reload } = useDashboardLoaded(pathname ?? "", () =>
    listNotificationsNotificationsGet(),
  );

  useEffect(() => {
    if (!open) return;
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const unread = data?.unread_count ?? 0;

  function toggle() {
    // Opening re-reads, so an alert that arrived since the last page load shows up.
    if (!open) reload();
    setActionError(null);
    setOpen(!open);
  }

  async function openAlert(item: NotificationItem) {
    setActionError(null);
    try {
      if (!item.read_at) {
        const result = await markNotificationReadNotificationsNotificationIdReadPost({
          path: { notification_id: item.id },
        });
        if (!result.data) {
          setActionError("Could not mark this alert as read.");
          return;
        }
      }
    } catch {
      setActionError("Could not mark this alert as read.");
      return;
    }
    reload();
    setOpen(false);
    if (item.link) router.push(item.link);
  }

  async function markAll() {
    setActionError(null);
    try {
      const result = await markAllReadNotificationsReadAllPost();
      if (!result.data) {
        setActionError("Could not mark the alerts as read.");
        return;
      }
    } catch {
      setActionError("Could not mark the alerts as read.");
      return;
    }
    reload();
  }

  return (
    <div className="bell">
      <button
        type="button"
        className="bell-button"
        aria-label={bellLabel(unread)}
        aria-expanded={open}
        aria-haspopup="true"
        onClick={toggle}
      >
        <svg viewBox="0 0 16 16" width="18" height="18" aria-hidden="true">
          <path
            d="M8 2a4 4 0 0 0-4 4v2.5L2.5 11h11L12 8.5V6a4 4 0 0 0-4-4zM6.5 13a1.5 1.5 0 0 0 3 0"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        {unread > 0 && <span className="bell-badge">{badgeText(unread)}</span>}
      </button>

      {open && (
        <div className="bell-panel" role="region" aria-label="Notifications">
          <div className="bell-head">
            <strong>Notifications</strong>
            <button
              type="button"
              className="button button-small button-secondary"
              disabled={unread === 0}
              onClick={() => void markAll()}
            >
              Mark all as read
            </button>
          </div>
          {actionError && (
            <p className="notice notice-error" role="alert">
              {actionError}
            </p>
          )}
          {data && data.items.length === 0 && <p className="bell-empty">No notifications.</p>}
          <ul className="bell-list">
            {(data?.items ?? []).map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  className={item.read_at ? "bell-item" : "bell-item bell-item-unread"}
                  onClick={() => void openAlert(item)}
                >
                  <span>{item.title}</span>
                  <span className="bell-when">{formatWhen(item.created_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
