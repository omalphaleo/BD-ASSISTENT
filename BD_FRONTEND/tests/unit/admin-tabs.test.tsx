/**
 * Tests for the Admin sub-tabs and the main-menu rules that go with them (task T-213).
 *
 * Needed so the admin screens stay out of the main menu while Admin stays highlighted on each of
 * them, and so the tab row marks the right tab for every admin URL (including Users at /users).
 */
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AdminTabs from "@/components/admin/AdminTabs";
import DevTestingTabs from "@/components/admin/DevTestingTabs";
import { DEV_TESTING_TABS, activeDevTestingTab } from "@/lib/admin/dev-testing-tabs";
import { ADMIN_TABS, activeAdminTab, adminTabsFor } from "@/lib/admin/tabs";
import { AuthProvider } from "@/lib/auth-context";
import { activeNavPath, mainMenuItems } from "@/lib/nav-active";
import { NAV_ITEMS } from "@/lib/nav-items";

const pathnameMock = vi.hoisted(() => ({ value: "/admin" }));
vi.mock("next/navigation", () => ({ usePathname: () => pathnameMock.value }));

describe("main menu with the Admin tabs", () => {
  it("shows Setup, Dev testing right after it, and My profile, but none of the sub-tab screens", () => {
    const labels = mainMenuItems(NAV_ITEMS).map((item) => item.label);

    expect(labels).toContain("Setup");
    expect(labels[labels.indexOf("Setup") + 1]).toBe("Dev testing");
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
      "/admin/mappings",
      "/users",
    ]) {
      expect(activeNavPath(items, path)).toBe("/admin");
    }
    // The two testing tools highlight their own menu link, not Admin (T-261).
    for (const path of ["/dev-testing", "/dev-testing/test-recipients", "/dev-testing/test-clock"]) {
      expect(activeNavPath(items, path)).toBe("/dev-testing");
    }
    expect(activeNavPath(items, "/profile")).toBe("/profile");
  });
});

describe("activeAdminTab", () => {
  it("maps each admin URL to its tab and anything else to null", () => {
    expect(activeAdminTab("/admin")).toBeNull(); // redirects to Sending limits
    expect(activeAdminTab("/admin/limits")).toBe("limits");
    expect(activeAdminTab("/admin/mailboxes")).toBe("mailboxes");
    expect(activeAdminTab("/admin/test-recipients")).toBeNull(); // moved to Dev testing
    expect(activeAdminTab("/admin/mappings")).toBe("mappings");
    expect(activeAdminTab("/admin/source-profiles")).toBeNull();
    expect(activeAdminTab("/users")).toBe("users");
    expect(activeAdminTab("/leads")).toBeNull();
  });
});

/** Renders the tab row for a user, inside the provider the real (app) layout supplies. */
function renderTabs(role: "rep" | "admin") {
  const user = { id: "1", email: `${role}@example.test`, role, must_change_password: false } as const;
  return render(
    <AuthProvider user={user} csrfToken="test-csrf-token">
      <AdminTabs />
    </AuthProvider>,
  );
}

describe("adminTabsFor", () => {
  it("keeps Users admin only and gives a manager no tab", () => {
    expect(adminTabsFor("admin").map((tab) => tab.id)).toEqual(["limits", "mailboxes", "mappings", "users"]);
    expect(adminTabsFor("rep").map((tab) => tab.id)).toEqual(["limits", "mailboxes", "mappings"]);
    expect(adminTabsFor("manager")).toEqual([]);
  });
});

describe("AdminTabs", () => {
  it("rep: sees Sending limits, Mailboxes and Mappings but never Users (T-547)", () => {
    pathnameMock.value = "/admin/limits";
    renderTabs("rep");

    const nav = screen.getByRole("navigation", { name: "Setup sections" });
    expect(within(nav).getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Sending limits",
      "Mailboxes",
      "Mappings",
    ]);
    expect(within(nav).queryByRole("link", { name: "Users" })).not.toBeInTheDocument();
  });

  it("admin: lists the four tabs (no Overview, no testing tools) and marks the one for the current page", () => {
    pathnameMock.value = "/admin/mailboxes";
    renderTabs("admin");

    const nav = screen.getByRole("navigation", { name: "Setup sections" });
    expect(within(nav).getAllByRole("link")).toHaveLength(ADMIN_TABS.length);
    expect(within(nav).getByRole("link", { name: "Mailboxes" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(ADMIN_TABS).toHaveLength(4);
    expect(within(nav).queryByRole("link", { name: "Test clock" })).not.toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "Test recipients" })).not.toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "Overview" })).not.toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Sending limits" })).not.toHaveAttribute(
      "aria-current",
    );
    expect(within(nav).getByRole("link", { name: "Users" })).toHaveAttribute("href", "/users");
  });
});

describe("Dev testing tabs", () => {
  it("maps each dev-testing URL to its tab and anything else to null", () => {
    expect(activeDevTestingTab("/dev-testing/test-recipients")).toBe("recipients");
    expect(activeDevTestingTab("/dev-testing/test-clock")).toBe("clock");
    expect(activeDevTestingTab("/dev-testing/simulate-reply")).toBe("simulate-reply"); // M6-B7
    expect(activeDevTestingTab("/dev-testing")).toBeNull(); // redirects to Test recipients
    expect(activeDevTestingTab("/admin/limits")).toBeNull();
  });

  it("lists Test recipients and Test clock and marks the current one", () => {
    pathnameMock.value = "/dev-testing/test-clock";
    render(<DevTestingTabs />);

    const nav = screen.getByRole("navigation", { name: "Dev testing sections" });
    expect(within(nav).getAllByRole("link")).toHaveLength(DEV_TESTING_TABS.length);
    expect(within(nav).getByRole("link", { name: "Test clock" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Test recipients" })).toHaveAttribute(
      "href",
      "/dev-testing/test-recipients",
    );
  });
});
