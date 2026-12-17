/**
 * Leads search route (task M3-A3).
 *
 * Needed so the menu link "Leads" (/leads) opens the lead search screen, replacing the M1
 * placeholder. The page only renders the client component (inside the Suspense boundary the address read needs); every rule and permission is
 * enforced by the server.
 * T-531: every other page has 20% taller form controls (tokens in globals.css); this page keeps
 * the old sizes by setting the four height tokens back while it is shown. The style tag is
 * rendered with the page, so there is no flash, it also covers dialogs and flyouts (they are
 * drawn outside the page's own element) and it disappears when the user navigates away.
 */
import { Suspense } from "react";

import SearchScreen from "@/components/search/SearchScreen";

/** The pre-T-531 control heights, restored for this page only (see the file header). */
const LEADS_CONTROL_HEIGHTS = `:root{--field-height:40px;--control-height:40px;--control-height-md:40px;--control-height-sm:32px}`;

/** Renders the Leads search screen. */
export default function LeadsPage() {
  // useSearchParams (the status tab in the address) needs a Suspense boundary in Next.js.
  return (
    <>
      <style>{LEADS_CONTROL_HEIGHTS}</style>
      <Suspense fallback={<p aria-live="polite">Loading…</p>}>
        <SearchScreen />
      </Suspense>
    </>
  );
}
