/**
 * Component tests for the header menus and the narrow-screen drawer (Phase 4).
 *
 * Needed so the Leads group, the Admin menu, the user menu and the drawer keep their keyboard
 * behaviour (Escape closes and returns focus, aria-expanded, focus trapped in the drawer) and the
 * active page stays marked. The router, link and logout call are faked; users are synthetic.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AppShell from "@/components/AppShell";
import type { UserResponse } from "@/lib/api-client";
import { AuthProvider } from "@/lib/auth-context";

const nav = vi.hoisted(() => ({ pathname: "/leads" }));

// Stand-in for the router hooks (no router in jsdom); the path is set per test.
vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({ replace: vi.fn(), refresh: vi.fn() }),
}));
vi.mock("@/lib/api-client", () => ({ logoutAuthLogoutPost: vi.fn() }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const REP: UserResponse = { id: "1", email: "rep@example.test", role: "rep", must_change_password: false };
const ADMIN: UserResponse = { id: "2", email: "admin@example.test", role: "admin", must_change_password: false };

function shellTree(user: UserResponse) {
  return (
    <AuthProvider user={user} csrfToken="test-csrf-token">
      <AppShell user={user}>
        <p>Page body</p>
      </AppShell>
    </AuthProvider>
  );
}

function renderShell(user: UserResponse) {
  return render(shellTree(user));
}

const main = () => screen.getByRole("navigation", { name: "Main" });

beforeEach(() => {
  nav.pathname = "/leads";
});

describe("Leads group", () => {
  it("Leads is a tile link; its chevron toggle ('Leads menu') opens and closes Import and Opt-outs", async () => {
    // Off the Leads pages the group starts closed (on one of its pages it opens by itself).
    nav.pathname = "/dashboard";
    renderShell(REP);

    expect(within(main()).getByRole("link", { name: "Leads" })).toHaveAttribute("href", "/leads");
    expect(within(main()).queryByRole("link", { name: "Import" })).not.toBeInTheDocument();

    const arrow = within(main()).getByRole("button", { name: "Leads menu" });
    expect(arrow).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(arrow);
    expect(arrow).toHaveAttribute("aria-expanded", "true");
    expect(within(main()).getByRole("link", { name: "Import" })).toHaveAttribute("href", "/leads/import");
    expect(within(main()).getByRole("link", { name: "Opt-outs" })).toHaveAttribute("href", "/opt-outs");

    await userEvent.click(arrow);
    expect(arrow).toHaveAttribute("aria-expanded", "false");
    expect(within(main()).queryByRole("link", { name: "Import" })).not.toBeInTheDocument();
  });

  it("the group is expanded while one of its pages is current", () => {
    nav.pathname = "/opt-outs";
    renderShell(REP);

    expect(within(main()).getByRole("button", { name: "Leads menu" })).toHaveAttribute("aria-expanded", "true");
    expect(within(main()).getByRole("link", { name: "Opt-outs" })).toHaveAttribute("aria-current", "page");
  });

  it("moving to a page outside the group collapses a group that opened by itself", () => {
    nav.pathname = "/leads";
    const { rerender } = renderShell(REP);
    expect(within(main()).getByRole("link", { name: "Import" })).toBeInTheDocument();

    nav.pathname = "/dashboard";
    rerender(shellTree(REP));

    expect(within(main()).queryByRole("link", { name: "Import" })).not.toBeInTheDocument();
  });
});

describe("active state", () => {
  it("on /leads only the Leads link is current", () => {
    renderShell(REP);

    expect(within(main()).getByRole("link", { name: "Leads" })).toHaveAttribute("aria-current", "page");
    expect(within(main()).getByRole("link", { name: "Dashboard" })).not.toHaveAttribute("aria-current");
  });

  it("on an Import tab the Leads group is marked active and Import is the current item", async () => {
    nav.pathname = "/leads/quarantine";
    const { container } = renderShell(REP);

    // The group is marked active and is open by itself, so no click is needed to see Import.
    expect(container.querySelector('.side-group[data-active="true"]')).toBeInTheDocument();
    expect(within(main()).getByRole("link", { name: "Leads" })).not.toHaveAttribute("aria-current");
    expect(within(main()).getByRole("link", { name: "Import" })).toHaveAttribute("aria-current", "page");
  });

  it("on an admin tab (Users) the Setup item is current inside the Settings menu", async () => {
    nav.pathname = "/users";
    renderShell(ADMIN);

    // The Settings menu opens by itself while one of its pages is current (its button is "Settings" since 72f1017).
    expect(within(main()).getByRole("button", { name: "Settings" })).toHaveAttribute("aria-expanded", "true");
    expect(within(main()).getByRole("link", { name: "Configuration" })).toHaveAttribute("aria-current", "page");
    expect(within(main()).getByRole("link", { name: "Dev testing" })).not.toHaveAttribute("aria-current");
  });
});

describe("parent highlight", () => {
  // `data-active` on the parent row is what the highlight style keys on (colours are CSS only).
  const leads = () => within(main()).getByRole("link", { name: "Leads" });
  const arrow = () => within(main()).getByRole("button", { name: "Leads menu" });

  it.each([
    ["/leads/import", "Import"],
    ["/leads/import/123", "Import"],
    ["/opt-outs", "Opt-outs"],
  ])("on %s Leads is highlighted and only %s is the current page", (path, child) => {
    nav.pathname = path;
    renderShell(REP);

    expect(leads()).toHaveAttribute("data-active", "true");
    expect(leads()).not.toHaveAttribute("aria-current");
    expect(within(main()).getByRole("link", { name: child })).toHaveAttribute("aria-current", "page");
    expect(main().querySelectorAll('[aria-current="page"]')).toHaveLength(1);
  });

  it("marks the Settings button the same way as the Leads link", () => {
    nav.pathname = "/users";
    renderShell(ADMIN);

    const settings = within(main()).getByRole("button", { name: "Settings" });
    expect(settings).toHaveAttribute("data-active", "true");
    expect(settings).not.toHaveAttribute("aria-current");
    expect(leads()).not.toHaveAttribute("data-active");
  });

  it.each(["/leads", "/leads/abc"])("on %s Leads is highlighted and no sub-item is", (path) => {
    nav.pathname = path;
    renderShell(REP);

    expect(leads()).toHaveAttribute("data-active", "true");
    for (const name of ["Import", "Opt-outs"]) {
      expect(within(main()).getByRole("link", { name })).not.toHaveAttribute("aria-current");
    }
  });

  it("keeps the highlight when the arrow closes and reopens the menu", async () => {
    nav.pathname = "/opt-outs";
    renderShell(REP);

    await userEvent.click(arrow());
    expect(leads()).toHaveAttribute("data-active", "true");
    await userEvent.click(arrow());
    expect(leads()).toHaveAttribute("data-active", "true");
  });

  it("does not highlight a menu opened from another page", async () => {
    nav.pathname = "/dashboard";
    renderShell(REP);

    await userEvent.click(arrow());
    expect(leads()).not.toHaveAttribute("data-active");
  });

  it("highlights Leads in the small-screen menu on a sub-page", async () => {
    nav.pathname = "/opt-outs";
    renderShell(REP);

    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    const drawer = screen.getByRole("dialog", { name: "Menu" });
    expect(within(drawer).getByRole("link", { name: "Leads" })).toHaveAttribute("data-active", "true");
    expect(within(drawer).getByRole("link", { name: "Leads" })).not.toHaveAttribute("aria-current");
    expect(within(drawer).getByRole("link", { name: "Opt-outs" })).toHaveAttribute("aria-current", "page");
  });
});

describe("role visibility", () => {
  it("rep: the Settings menu holds Settings and Setup (T-547); there is no Dev testing", async () => {
    renderShell(REP);

    // A rep sees two entries (Email Settings, Configuration), so they sit in the closed "Settings" group.
    await userEvent.click(within(main()).getByRole("button", { name: "Settings" }));
    expect(within(main()).getByRole("link", { name: "Email Settings" })).toHaveAttribute("href", "/content/voice");
    expect(within(main()).getByRole("link", { name: "Configuration" })).toHaveAttribute("href", "/admin");
    expect(screen.queryByRole("link", { name: "Dev testing" })).not.toBeInTheDocument();
  });
});

describe("drawer menu", () => {
  it("opens from the menu button with the same entries, traps Tab and returns focus on Escape", async () => {
    renderShell(ADMIN);
    const opener = screen.getByRole("button", { name: "Open menu" });

    await userEvent.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Menu" });
    const drawerNav = within(dialog).getByRole("navigation", { name: "Menu" });
    for (const name of ["Dashboard", "Leads", "Import", "Opt-outs", "Campaigns", "Review", "Outbox",
      "Knowledge base", "Email Settings", "Configuration", "Dev testing", "My profile"]) {
      expect(within(drawerNav).getByRole("link", { name })).toBeInTheDocument();
    }
    expect(within(drawerNav).getByRole("button", { name: "Sign out" })).toBeInTheDocument();

    // Shift+Tab from the first focusable item wraps to the last one (focus stays inside).
    await userEvent.tab({ shift: true });
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("rep: the drawer has no Admin or Dev testing, and choosing a link closes it", async () => {
    renderShell(REP);

    await userEvent.click(screen.getByRole("button", { name: "Open menu" }));
    const dialog = screen.getByRole("dialog", { name: "Menu" });
    expect(within(dialog).queryByRole("link", { name: "Dev testing" })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("link", { name: "Admin" })).not.toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole("link", { name: "Campaigns" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
