"use client";

/**
 * The single "Mappings" admin page body: a Source profile tab and a Manual mapping tab (T-192, T-194).
 *
 * Needed so the two mapping tools sit under one menu entry: Source profile decides which file
 * column means what, Manual mapping decides what a value (industry, state) becomes. The tabs use
 * the same underline style as the Import sub-tabs and there is no page heading. It only switches
 * between the two existing screens; every call and rule lives in them and on the server.
 */
import { useState } from "react";

import MappingsScreen from "@/components/admin/MappingsScreen";
import SourceProfilesAdmin from "@/components/import/SourceProfilesAdmin";

type HubTab = "source-profile" | "manual-mapping";

/** Renders the two underline tabs and the chosen screen. */
export default function MappingsHub() {
  const [tab, setTab] = useState<HubTab>("source-profile");

  return (
    <section>
      <div className="tabs" role="group" aria-label="Mapping area">
        <button
          className="tab"
          type="button"
          aria-current={tab === "source-profile" ? "page" : undefined}
          onClick={() => setTab("source-profile")}
        >
          Source profile
        </button>
        <button
          className="tab"
          type="button"
          aria-current={tab === "manual-mapping" ? "page" : undefined}
          onClick={() => setTab("manual-mapping")}
        >
          Manual mapping
        </button>
      </div>
      {tab === "source-profile" ? <SourceProfilesAdmin /> : <MappingsScreen />}
    </section>
  );
}
