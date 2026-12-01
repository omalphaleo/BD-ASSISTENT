"use client";

/**
 * The reference mappings admin screen, shown as the Manual mapping tab (tasks M2-B6, T-192, T-194).
 *
 * Needed so an admin can keep the industry and state mappings up to date without a code
 * change. It only switches between the two panels with a compact segmented toggle; every call and
 * every rule lives in the panels and on the server, which allows or refuses each request.
 */
import { useState } from "react";

import IndustryMappingsPanel from "@/components/admin/IndustryMappingsPanel";
import StateMappingsPanel from "@/components/admin/StateMappingsPanel";

type Tab = "industries" | "states";

/** Renders the Industries/States toggle and the chosen panel. */
export default function MappingsScreen() {
  const [tab, setTab] = useState<Tab>("industries");

  return (
    <section>
      <div className="segmented" role="group" aria-label="Mapping type">
        <button
          className="segmented-item"
          type="button"
          aria-pressed={tab === "industries"}
          onClick={() => setTab("industries")}
        >
          Industries
        </button>
        <button
          className="segmented-item"
          type="button"
          aria-pressed={tab === "states"}
          onClick={() => setTab("states")}
        >
          States
        </button>
      </div>
      {tab === "industries" ? <IndustryMappingsPanel /> : <StateMappingsPanel />}
    </section>
  );
}
