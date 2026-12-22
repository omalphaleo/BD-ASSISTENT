/**
 * Component tests for the signed-in shell (task B4).
 *
 * Needed so the frame every signed-in screen shares (title, user, navigation, sign-out) keeps
 * working, and so admin-only links stay hidden from other roles. Hiding links is cosmetic; the
 * server enforces access. The router and API client are faked, and the users are synthetic.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import AppShell from "@/components/AppShell";
import type { UserResponse } from "@/lib/api-client";
import {
  clampSidebarWidth,
  SIDEBAR_DEFAULT_WIDTH,
  SIDEBAR_MAX_WIDTH,
  SIDEBAR_MIN_WIDTH,
} from "@/components/ShellFrame";
import { AuthProvider } from "@/lib/auth-context";

// Stand-in for the Next.js router hooks used by NavBar and LogoutButton (no router in jsdom).
vi.mock("next/navigation", () => ({
  usePathname: () => "/leads",
  useRouter: () => ({ replace: vi.fn(), refresh: vi.fn() }),
}));

// Stand-in for the generated logout call, so importing LogoutButton never touches the network.
vi.mock("@/lib/api-client", () => ({ logoutAuthLogoutPost: vi.fn() }));

// Stand-in for next/link, which needs the Next.js router at runtime; a plain anchor is enough
// to check which links are shown.
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

/** Renders the shell for a user, wrapped in the provider the real (app) layout supplies. */
function renderShell(user: UserResponse) {
  return render(
    <AuthProvider user={user} csrfToken="test-csrf-token">
      <AppShell user={user}>
        <p>Page body</p>
      </AppShell>
    </AuthProvider>,
  );
}

const REP: UserResponse = { id: "1", email: "rep@example.test", role: "rep", must_change_password: false };
const ADMIN: UserResponse = { id: "2", email: "admin@example.test", role: "admin", must_change_password: false };

describe("AppShell", () => {
  it("rep: shows the title, email and role, the page body and Sign out inside the user menu", async () => {
    renderShell(REP);

    // The brand shows in the sidebar and, on narrow screens, in the top strip.
    expect(screen.getAllByText("Alphaleo BD").length).toBeGreaterThan(0);
    expect(screen.getByText("Page body")).toBeInTheDocument();
    // Phase 4: Sign out lives in the user menu, opened by the button showing email and role.
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "rep@example.test (rep)" }));
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "My profile" })).toHaveAttribute("href", "/profile");
  });

  it("rep: sees Setup in the Settings menu but no Users or Dev testing link (T-547)", async () => {
    renderShell(REP);

    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Leads" })).toBeInTheDocument();
    // Setup is inside the Settings menu, closed until opened.
    expect(within(nav).queryByRole("link", { name: "Configuration" })).not.toBeInTheDocument();
    await userEvent.click(within(nav).getByRole("button", { name: "Settings" }));
    expect(within(nav).getByRole("link", { name: "Configuration" })).toHaveAttribute("href", "/admin");
    expect(within(nav).queryByRole("link", { name: "Users" })).not.toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "Dev testing" })).not.toBeInTheDocument();
  });

  it("admin: Setup and Dev testing sit in the Settings menu; Users stays an Admin tab (T-213)", async () => {
    renderShell(ADMIN);

    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Configuration" })).not.toBeInTheDocument();
    await userEvent.click(within(nav).getByRole("button", { name: "Settings" }));
    expect(within(nav).getByRole("link", { name: "Email Settings" })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Configuration" })).toHaveAttribute("href", "/admin");
    expect(within(nav).getByRole("link", { name: "Dev testing" })).toHaveAttribute(
      "href",
      "/dev-testing",
    );
    expect(within(nav).queryByRole("link", { name: "Users" })).not.toBeInTheDocument();
  });

  it("the sidebar marks the current page and opens the Leads section while a Leads page is current", () => {
    renderShell(REP);

    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Leads" })).toHaveAttribute("aria-current", "page");
    // The pathname is /leads, so the Leads section is open and its child pages are listed.
    const toggle = within(nav).getByRole("button", { name: "Leads menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(within(nav).getByRole("link", { name: "Import" })).toBeInTheDocument();
  });

  it("a section toggle closes and reopens its pages and reports aria-expanded", async () => {
    renderShell(REP);

    const nav = screen.getByRole("navigation", { name: "Main" });
    const toggle = within(nav).getByRole("button", { name: "Leads menu" });
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(nav).queryByRole("link", { name: "Import" })).not.toBeInTheDocument();
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(within(nav).getByRole("link", { name: "Import" })).toBeInTheDocument();
  });

  it("admin: the Settings menu section starts closed and its toggle opens it", async () => {
    renderShell(ADMIN);

    const nav = screen.getByRole("navigation", { name: "Main" });
    const toggle = within(nav).getByRole("button", { name: "Settings" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  it("the account button shows initials, the name and a menu, and the strip holds no navigation links", async () => {
    renderShell(REP);

    const button = screen.getByRole("button", { name: "rep@example.test (rep)" });
    expect(within(button).getByText("RE")).toBeInTheDocument(); // initials from "rep"
    expect(screen.getAllByRole("navigation").every((nav) => nav.getAttribute("aria-label") !== "Account")).toBe(true);
  });

  it("the sidebar can be hidden and shown again, and the choice is remembered", async () => {
    window.localStorage.clear();
    const { container, unmount } = renderShell(REP);
    const frame = container.querySelector(".app-shell");
    expect(frame).toHaveAttribute("data-sidebar", "open");

    const hide = screen.getByRole("button", { name: "Hide sidebar" });
    expect(hide).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(hide);
    expect(frame).toHaveAttribute("data-sidebar", "closed");
    expect(screen.getByRole("button", { name: "Show sidebar" })).toHaveAttribute("aria-expanded", "false");

    // A new visit starts with the saved choice.
    unmount();
    const again = renderShell(REP);
    await screen.findByRole("button", { name: "Show sidebar" });
    expect(again.container.querySelector(".app-shell")).toHaveAttribute("data-sidebar", "closed");

    await userEvent.click(screen.getByRole("button", { name: "Show sidebar" }));
    expect(again.container.querySelector(".app-shell")).toHaveAttribute("data-sidebar", "open");
    window.localStorage.clear();
  });

  it("the sidebar edge is a keyboard-adjustable separator that remembers its width and resets on double-click", async () => {
    window.localStorage.clear();
    const { container } = renderShell(REP);
    const handle = screen.getByRole("separator", { name: "Resize sidebar" });
    const frame = container.querySelector(".app-shell") as HTMLElement;
    expect(handle).toHaveAttribute("aria-valuenow", String(SIDEBAR_DEFAULT_WIDTH));
    expect(frame.style.getPropertyValue("--sidebar-width")).toBe(`${SIDEBAR_DEFAULT_WIDTH}px`);

    handle.focus();
    await userEvent.keyboard("{ArrowRight}");
    // ArrowRight widens by 10px.
    const widened = SIDEBAR_DEFAULT_WIDTH + 10;
    expect(handle).toHaveAttribute("aria-valuenow", String(widened));
    expect(frame.style.getPropertyValue("--sidebar-width")).toBe(`${widened}px`);
    expect(window.localStorage.getItem("alphaleo.sidebar-width")).toBe(String(widened));

    await userEvent.keyboard("{Home}");
    expect(handle).toHaveAttribute("aria-valuenow", String(SIDEBAR_MIN_WIDTH));
    await userEvent.keyboard("{End}");
    expect(handle).toHaveAttribute("aria-valuenow", String(SIDEBAR_MAX_WIDTH));

    await userEvent.dblClick(handle);
    expect(handle).toHaveAttribute("aria-valuenow", String(SIDEBAR_DEFAULT_WIDTH));
    window.localStorage.clear();
  });

  it("clampSidebarWidth keeps the width between the smallest and the largest value", () => {
    expect(clampSidebarWidth(50)).toBe(SIDEBAR_MIN_WIDTH);
    expect(clampSidebarWidth(900)).toBe(SIDEBAR_MAX_WIDTH);
    expect(clampSidebarWidth(200.4)).toBe(200);
  });
});
