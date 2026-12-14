"use client";

/**
 * Reads whether real sending is switched on (GET /compliance/sending-mode, read-only).
 *
 * Needed so screens can say "test mode" only when the server says so. Returns true (real sending
 * on), false (test mode) or null while loading, when the call fails, or when the server cannot
 * tell: callers must then claim neither, because a wrong claim about delivery is worse than none.
 */
import { useEffect, useState } from "react";

import { getSendingModeComplianceSendingModeGet } from "@/lib/outbox/api";

/** True = real sending on, false = test mode, null = not known. */
export function useRealSendingEnabled(): boolean | null {
  const [enabled, setEnabled] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    getSendingModeComplianceSendingModeGet()
      .then((result) => {
        if (!cancelled) setEnabled(result.data?.real_sending_enabled ?? null);
      })
      .catch(() => {
        if (!cancelled) setEnabled(null); // unreadable: say nothing
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return enabled;
}
