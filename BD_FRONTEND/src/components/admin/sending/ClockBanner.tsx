"use client";

/**
 * The "clock is shifted" banner shown above every screen to admins (task M5-A9, decision 1).
 *
 * Needed because while the test clock is shifted every date the app shows and every send time
 * differs from real time, and an admin working on any screen must not forget it. Only admins can
 * read the clock (GET /test-clock is admin only), so for other roles this renders nothing and
 * makes no request. It re-reads when the clock screen announces a change; there is no polling.
 * A failed read shows nothing: the banner is a reminder, never a blocker.
 */
import Link from "next/link";
import { useEffect } from "react";

import { getClockTestClockGet } from "@/lib/admin/api";
import { CLOCK_CHANGED_EVENT, formatClockOffset } from "@/lib/admin/sending";
import { useAdminLoaded } from "@/lib/admin/use-admin";
import { formatWhen } from "@/lib/outbox/outbox";

/** Renders the banner for an admin while the offset is not zero; otherwise nothing. */
export default function ClockBanner({ role }: Readonly<{ role: string }>) {
  // Split so a non-admin never mounts the loader and therefore never makes the request.
  return role === "admin" ? <AdminClockBanner /> : null;
}

/** Reads the clock once, and again whenever the clock screen announces a change. */
function AdminClockBanner() {
  const { data, reload } = useAdminLoaded(() => getClockTestClockGet());

  useEffect(() => {
    window.addEventListener(CLOCK_CHANGED_EVENT, reload);
    return () => window.removeEventListener(CLOCK_CHANGED_EVENT, reload);
  }, [reload]);

  if (!data?.shifted) return null;
  return (
    <p className="notice notice-warning" role="status">
      The test clock is shifted ({formatClockOffset(data.offset_seconds)}). The app thinks it is{" "}
      {formatWhen(data.current_time)}. <Link href="/dev-testing/test-clock">Open the test clock</Link>
    </p>
  );
}
