/**
 * Tests for the main-menu rules of the Import area (task T-173; theme tests removed in T-588).
 *
 * Needed so Quarantine, Duplicates and Unassigned stay out of the main menu while Import stays
 * highlighted on their pages.
 */
import { describe, expect, it } from "vitest";

import { activeNavPath, mainMenuItems } from "@/lib/nav-active";
import { NAV_ITEMS } from "@/lib/nav-items";

describe("main menu", () => {
  it("hides Quarantine, Duplicates and Unassigned, keeps Import and Leads", () => {
    const labels = mainMenuItems(NAV_ITEMS).map((item) => item.label);

    expect(labels).toContain("Import");
    expect(labels).toContain("Leads");
    expect(labels).not.toContain("Quarantine");
    expect(labels).not.toContain("Duplicates");
    expect(labels).not.toContain("Unassigned");
  });

  it("shows one Settings link instead of Voice and profiles and Structures", () => {
    const items = mainMenuItems(NAV_ITEMS);
    const labels = items.map((item) => item.label);

    expect(labels).toContain("Email Settings"); // renamed from "Writing style" in 72f1017 (SETTINGS_LABEL)
    expect(labels).not.toContain("Voice and profiles");
    expect(labels).not.toContain("Structures");
    expect(activeNavPath(items, "/content/structures")).toBe("/content/voice");
    expect(activeNavPath(items, "/content/profiles")).toBe("/content/voice");
    expect(activeNavPath(items, "/content/knowledge")).toBe("/content/knowledge");
  });

  it("sub-tab pages and a single import highlight Import, a lead page highlights Leads", () => {
    const items = mainMenuItems(NAV_ITEMS);

    expect(activeNavPath(items, "/leads/quarantine")).toBe("/leads/import");
    expect(activeNavPath(items, "/leads/unassigned")).toBe("/leads/import");
    expect(activeNavPath(items, "/leads/import/abc")).toBe("/leads/import");
    expect(activeNavPath(items, "/leads/some-person-id")).toBe("/leads");
    expect(activeNavPath(items, "/nowhere")).toBeNull();
  });
});
