/**
 * Unit tests for the shared Tabs component in src/components/ui (T-262).
 *
 * Needed so the one tab bar used on every page keeps its semantics: nav tabs with links and
 * aria-current, button tabs that call onSelect, tablist tabs with aria-selected, a roving tab
 * stop and arrow-key focus movement, and counts only on tabs that pass one. Written, not run.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import Tabs from "@/components/ui/Tabs";

const ITEMS = [
  { id: "a", label: "Alpha" },
  { id: "b", label: "Beta" },
  { id: "c", label: "Gamma" },
];

describe("Tabs, nav variant", () => {
  it("route tabs are links in a named nav and only the current one has aria-current", () => {
    render(
      <Tabs
        label="Admin sections"
        activeId="b"
        tabs={ITEMS.map((item) => ({ ...item, href: `/${item.id}` }))}
      />,
    );

    const nav = screen.getByRole("navigation", { name: "Admin sections" });
    expect(nav).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Beta" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Alpha" })).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("link", { name: "Gamma" })).toHaveAttribute("href", "/c");
  });

  it("button tabs call onSelect with their id", async () => {
    const onSelect = vi.fn();
    render(<Tabs label="Lead status" activeId="a" tabs={ITEMS} onSelect={onSelect} />);

    await userEvent.click(screen.getByRole("button", { name: "Gamma" }));

    expect(onSelect).toHaveBeenCalledWith("c");
  });

  it("a count shows only on the tab that passes one, and can be hidden from screen readers", () => {
    render(
      <Tabs
        label="Lead status"
        activeId="a"
        tabs={[
          { id: "a", label: "Alpha", ariaLabel: "Alpha", badge: "12", badgeAriaHidden: true },
          { id: "b", label: "Beta", ariaLabel: "Beta" },
        ]}
      />,
    );

    expect(screen.getByRole("button", { name: "Alpha" })).toHaveTextContent("Alpha12");
    expect(screen.getByRole("button", { name: "Beta" })).toHaveTextContent(/^Beta$/);
    expect(screen.getByText("12")).toHaveAttribute("aria-hidden", "true");
  });
});

describe("Tabs, tablist variant", () => {
  it("uses tablist and tab roles with aria-selected and a roving tab stop", () => {
    render(<Tabs variant="tablist" label="Item status" activeId="b" tabs={ITEMS} onSelect={vi.fn()} />);

    expect(screen.getByRole("tablist", { name: "Item status" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Beta" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: "Alpha" })).toHaveAttribute("aria-selected", "false");
    expect(screen.getByRole("tab", { name: "Beta" })).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tab", { name: "Alpha" })).toHaveAttribute("tabindex", "-1");
  });

  it("arrow keys, Home and End move focus without selecting; Enter selects", async () => {
    const onSelect = vi.fn();
    render(<Tabs variant="tablist" label="Item status" activeId="a" tabs={ITEMS} onSelect={onSelect} />);
    screen.getByRole("tab", { name: "Alpha" }).focus();

    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Beta" })).toHaveFocus();
    await userEvent.keyboard("{End}");
    expect(screen.getByRole("tab", { name: "Gamma" })).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Alpha" })).toHaveFocus(); // wraps round
    await userEvent.keyboard("{ArrowLeft}");
    expect(screen.getByRole("tab", { name: "Gamma" })).toHaveFocus();
    expect(onSelect).not.toHaveBeenCalled();

    await userEvent.keyboard("{Enter}");
    expect(onSelect).toHaveBeenCalledWith("c");
  });
});
