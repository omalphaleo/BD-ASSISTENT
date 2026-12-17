/**
 * Tests for the menu model (Phase 4).
 *
 * Needed so the header, drop-downs and drawer keep showing each role exactly the entries it saw
 * before the reorganisation. Pure logic, synthetic roles only.
 */
import { describe, expect, it } from "vitest";

import { activeNavPath } from "@/lib/nav-active";
import { buildNavModel } from "@/lib/nav-menu";

const paths = (entries: readonly { path: string }[]) => entries.map((entry) => entry.path);

describe("buildNavModel", () => {
  it("rep: seven primary entries, Leads groups Import and Opt-outs, Settings only, My profile", () => {
    const model = buildNavModel("rep");

    expect(paths(model.primary)).toEqual([
      "/dashboard",
      "/leads",
      "/campaigns",
      "/review",
      "/outbox",
      "/replies",
      "/content/knowledge",
    ]);
    const leads = model.primary.find((entry) => entry.path === "/leads");
    expect(leads).toMatchObject({ kind: "group" });
    expect(leads?.kind === "group" && paths(leads.children)).toEqual(["/leads/import", "/opt-outs"]);
    // Settings is visible to every role (read-only); Setup is rep and admin (T-547); Dev testing is admin only.
    expect(model.adminMenu).toEqual([
      { label: "Settings", path: "/content/voice" },
      { label: "Setup", path: "/admin" },
    ]);
    expect(paths(model.userMenu)).toEqual(["/mailboxes", "/profile"]);
  });

  it("manager: same as a rep (Duplicates and Unassigned are Import tabs, not menu entries)", () => {
    const model = buildNavModel("manager");

    expect(paths(model.adminMenu)).toEqual(["/content/voice"]);
    // M7-D14: managers get no My mailboxes entry.
    expect(paths(model.userMenu)).toEqual(["/profile"]);
    expect(paths(model.allItems)).not.toContain("/mailboxes");
    expect(paths(model.allItems)).not.toContain("/admin");
    expect(paths(model.allItems)).not.toContain("/users");
    expect(paths(model.allItems)).not.toContain("/dev-testing");
  });

  it("admin: the admin menu holds Settings, Setup and Dev testing in that order", () => {
    const model = buildNavModel("admin");

    expect(model.adminMenu.map((item) => item.label)).toEqual(["Settings", "Setup", "Dev testing"]);
    expect(paths(model.adminMenu)).toEqual(["/content/voice", "/admin", "/dev-testing"]);
  });

  it("highlights the parent of a sub-page: Import tabs, Settings pages and admin tabs", () => {
    const items = buildNavModel("admin").allItems;

    expect(activeNavPath(items, "/leads/quarantine")).toBe("/leads/import");
    expect(activeNavPath(items, "/content/structures")).toBe("/content/voice");
    expect(activeNavPath(items, "/users")).toBe("/admin");
    expect(activeNavPath(items, "/dev-testing/test-clock")).toBe("/dev-testing");
    expect(activeNavPath(items, "/opt-outs")).toBe("/opt-outs");
  });
});
