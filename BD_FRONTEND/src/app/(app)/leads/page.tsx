/**
 * Leads search route (task M3-A3).
 *
 * Needed so the menu link "Leads" (/leads) opens the lead search screen, replacing the M1
 * placeholder. The page only renders the client component (inside the Suspense boundary the address read needs); every rule and permission is
 * enforced by the server.
 */
import { Suspense } from "react";

import SearchScreen from "@/components/search/SearchScreen";

/** Renders the Leads search screen. */
export default function LeadsPage() {
  // useSearchParams (the status tab in the address) needs a Suspense boundary in Next.js.
  return (
    <Suspense fallback={<p aria-live="polite">Loading…</p>}>
      <SearchScreen />
    </Suspense>
  );
}
