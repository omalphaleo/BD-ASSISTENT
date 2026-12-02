/**
 * Tests for the Admin sub-tabs and the main-menu rules that go with them (task T-213).
 *
 * Needed so the admin screens stay out of the main menu while Admin stays highlighted on each of
 * them, and so the tab row marks the right tab for every admin URL (including Users at /users).
 */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AdminTabs from "@/components/admin/AdminTabs";
import { ADMIN_TABS, activeAdminTab } from "@/lib/admin/tabs";
import { activeNavPath, mainMenuItems } from "@/lib/nav-active";
import { NAV_ITEMS } from "@/lib/nav-items";

const pathnameMock = vi.hoisted(() => ({ value: "/admin" }));
vi.mock("next/navigation", () => ({ usePathname: () => pathnameMock.value }));

describe("main menu with the Admin tabs", () => {
  it("shows Admin and My profile but none of the six admin screens", () => {
    const labels = mainMenuItems(NAV_ITEMS).map((item) => item.label);

    expect(labels).toContain("Admin");
    expect(labels).toContain("My profile");
    for (const hidden of [
      "Mappings",
      "Sending limits",
      "Mailboxes",
      "Test recipients",
      "Test clock",
      "Users",
    ]) {
      expect(labels).not.toContain(hidden);
    }
  });

  it("every admin page, including Users, highlights Admin", () => {
    const items = mainMenuItems(NAV_ITEMS);

    for (const path of [
      "/admin",
      "/admin/limits",
      "/admin/mailboxes",
      "/admin/test-recipients",
      "/admin/test-clock",
      "/admin/mappings",
      "/users",
    ]) {
      expect(activeNavPath(items, path)).toBe("/admin");
    }
    expect(activeNavPath(items, "/profile")).toBe("/profile");
  });
});

describe("activeAdminTab", () => {
  it("maps each admin URL to its tab and anything else to null", () => {
    expect(activeAdminTab("/admin")).toBeNull(); // redirects to Sending limits
    expect(activeAdminTab("/admin/limits")).toBe("limits");
    expect(activeAdminTab("/admin/mailboxes")).toBe("mailboxes");
    expect(activeAdminTab("/admin/test-recipients")).toBe("recipients");
    expect(activeAdminTab("/admin/test-clock")).toBe("clock");
    expect(activeAdminTab("/admin/mappings")).toBe("mappings");
    expect(activeAdminTab("/admin/source-profiles")).toBeNull();
    expect(activeAdminTab("/users")).toBe("users");
    expect(activeAdminTab("/leads")).toBeNull();
  });
});

describe("AdminTabs", () => {
  it("lists the six tabs (no Overview) and marks the one for the current page", () => {
    pathnameMock.value = "/admin/test-clock";
    render(<AdminTabs />);

    const nav = screen.getByRole("navigation", { name: "Admin sections" });
    expect(within(nav).getAllByRole("link")).toHaveLength(ADMIN_TABS.length);
    expect(within(nav).getByRole("link", { name: "Test clock" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(ADMIN_TABS).toHaveLength(6);
    expect(within(nav).queryByRole("link", { name: "Overview" })).not.toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Sending limits" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(within(nav).getByRole("link", { name: "Users" })).toHaveAttribute("href", "/users");
  });
});
