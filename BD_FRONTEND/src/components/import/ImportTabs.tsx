"use client";

/**
 * Horizontal sub-tabs of the Import area: Upload, Quarantine, Duplicates, Unassigned (T-173).
 *
 * Needed so the three review screens sit inside Import instead of the main menu. The count
 * badges come from the existing list endpoints (one row requested, only `total` read); a failed
 * count call just hides that badge. Tabs are filtered by role for convenience only; the server
 * enforces access.
 */
import Link from "next/link";
import { useEffect, useState } from "react";

import "@/lib/api-client";
import {
  listDuplicatesDuplicatesGet,
  listQuarantineQuarantineGet,
  listUnassignedPeopleUnassignedGet,
} from "@/lib/api/sdk.gen";
import { useCurrentUser } from "@/lib/auth-context";
import { QUARANTINE_CHANGED_EVENT } from "@/lib/quality/quarantine";
import { tabsForRole, type ImportTabId } from "@/lib/import/tabs";

type Counts = Partial<Record<ImportTabId, number>>;

/** Fetches the open totals for the tabs this role can see; missing keys mean "unknown". */
async function loadCounts(visible: ReadonlySet<ImportTabId>): Promise<Counts> {
  const query = { limit: 1, offset: 0 };
  const [quarantine, duplicates, unassigned] = await Promise.all([
    visible.has("quarantine")
      ? listQuarantineQuarantineGet({ query: { ...query, status: "open" } })
      : null,
    visible.has("duplicates")
      ? listDuplicatesDuplicatesGet({ query: { ...query, status: "open" } })
      : null,
    visible.has("unassigned") ? listUnassignedPeopleUnassignedGet({ query }) : null,
  ]);
  const counts: Counts = {};
  if (quarantine?.data) counts.quarantine = quarantine.data.total;
  if (duplicates?.data) counts.duplicates = duplicates.data.total;
  if (unassigned?.data) counts.unassigned = unassigned.data.total;
  return counts;
}

/** Renders the tab row; `active` is the tab of the page that shows it. */
export default function ImportTabs({ active }: Readonly<{ active: ImportTabId }>) {
  const { role } = useCurrentUser();
  const tabs = tabsForRole(role);
  const [counts, setCounts] = useState<Counts>({});

  // Bumped when a quarantined row is saved, released or discarded elsewhere on the page.
  const [refreshKey, setRefreshKey] = useState(0);
  useEffect(() => {
    const refresh = () => setRefreshKey((key) => key + 1);
    window.addEventListener(QUARANTINE_CHANGED_EVENT, refresh);
    return () => window.removeEventListener(QUARANTINE_CHANGED_EVENT, refresh);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const visible = new Set(tabsForRole(role).map((tab) => tab.id));
    loadCounts(visible)
      .then((loaded) => {
        if (!cancelled) setCounts(loaded);
      })
      .catch(() => {
        // Counts are decoration: on a network failure the tabs simply show no badge.
      });
    return () => {
      cancelled = true;
    };
  }, [role, refreshKey]);

  return (
    <nav className="tabs" aria-label="Import sections">
      {tabs.map((tab) => (
        <Link
          key={tab.id}
          href={tab.path}
          className="tab"
          aria-current={tab.id === active ? "page" : undefined}
        >
          {tab.label}
          {counts[tab.id] !== undefined && (
            <span className="tab-count">
              {counts[tab.id]}
              <span className="visually-hidden"> open</span>
            </span>
          )}
        </Link>
      ))}
    </nav>
  );
}
