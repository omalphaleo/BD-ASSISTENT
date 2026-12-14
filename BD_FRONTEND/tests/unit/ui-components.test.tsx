/**
 * Unit tests for the shared UI components in src/components/ui (T-260, phase 1).
 *
 * Needed so Button, Select, TextField, EmptyState, Skeleton, FilterSection and Chip keep the
 * behaviour every page now relies on (labels, disabled tooltips, aria attributes). Written in
 * phase 1 and not yet run (the project owner tests manually).
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import Button from "@/components/ui/Button";
import ButtonLink from "@/components/ui/ButtonLink";
import Chip from "@/components/ui/Chip";
import EmptyState from "@/components/ui/EmptyState";
import FilterSection from "@/components/ui/FilterSection";
import PageHeader from "@/components/ui/PageHeader";
import Select from "@/components/ui/Select";
import Skeleton from "@/components/ui/Skeleton";
import TextField from "@/components/ui/TextField";
import { BANDED_TABLE_CLASS } from "@/components/ui/bandedTable";

describe("Button", () => {
  it("disabled with a reason: the reason is the tooltip and clicks do nothing", async () => {
    const onClick = vi.fn();
    render(
      <Button disabled disabledReason="Select leads to assign" onClick={onClick}>
        Assign to
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Assign to" });

    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "Select leads to assign");
    await userEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("loading: the button is disabled and marked busy", () => {
    render(<Button loading>Save</Button>);

    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save" })).toHaveAttribute("aria-busy", "true");
  });

  it("defaults to type=button so it never submits a form by accident", () => {
    render(<Button>Go</Button>);

    expect(screen.getByRole("button", { name: "Go" })).toHaveAttribute("type", "button");
  });
});

describe("TextField and Select", () => {
  it("the label is tied to the input and an error is announced next to it", () => {
    render(<TextField label="Email address" error="Enter a valid email address." />);

    const input = screen.getByLabelText("Email address");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a valid email address.");
    expect(input).toHaveAccessibleDescription("Enter a valid email address.");
  });

  it("Select: the label names a native select", () => {
    render(
      <Select label="Per page" defaultValue="50">
        <option value="25">25</option>
        <option value="50">50</option>
      </Select>,
    );

    expect(screen.getByRole("combobox", { name: "Per page" })).toHaveValue("50");
  });
});

describe("EmptyState, Skeleton and Chip", () => {
  it("EmptyState shows the title, text and the action", () => {
    render(<EmptyState title="No leads yet" description="Import a file." action={<a href="/import">Import leads</a>} />);

    expect(screen.getByText("No leads yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Import leads" })).toBeInTheDocument();
  });

  it("Skeleton announces one loading status and hides the bars from screen readers", () => {
    const { container } = render(<Skeleton lines={3} />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    expect(container.querySelectorAll('[aria-hidden="true"]')).toHaveLength(3);
  });

  it("Chip: clicking calls onRemove and the accessible name is the remove label", async () => {
    const onRemove = vi.fn();
    render(<Chip label="CFO" removeLabel="Remove filter CFO" onRemove={onRemove} />);

    await userEvent.click(screen.getByRole("button", { name: "Remove filter CFO" }));

    expect(onRemove).toHaveBeenCalledOnce();
  });
});

describe("FilterSection", () => {
  it("collapsible: the heading button reports aria-expanded and the body is hidden while closed", async () => {
    const onToggle = vi.fn();
    const { rerender } = render(
      <FilterSection title="Filter by" regionLabel="Filter options" collapsible open={false} onToggle={onToggle} bodyId="body">
        <p>inside</p>
      </FilterSection>,
    );
    const heading = screen.getByRole("button", { name: "Filter by" });

    expect(heading).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("inside")).not.toBeInTheDocument();
    await userEvent.click(heading);
    expect(onToggle).toHaveBeenCalledOnce();

    rerender(
      <FilterSection title="Filter by" regionLabel="Filter options" collapsible open onToggle={onToggle} bodyId="body">
        <p>inside</p>
      </FilterSection>,
    );
    expect(screen.getByRole("button", { name: "Filter by" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("inside")).toBeInTheDocument();
  });

  it("not collapsible: a plain heading, always open, no button", () => {
    render(
      <FilterSection title="Saved segments" regionLabel="Saved segments">
        <p>body</p>
      </FilterSection>,
    );

    expect(screen.getByRole("region", { name: "Saved segments" })).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("body")).toBeInTheDocument();
  });
});

describe("PageHeader, ButtonLink and the banded table class (T-261)", () => {
  it("PageHeader shows the title, the description and the actions on one header", () => {
    render(
      <PageHeader
        title="Outbox"
        description="The sending queue."
        actions={<button type="button">Refresh</button>}
        actionsClassName="extra-actions"
      />,
    );

    const header = screen.getByRole("banner");
    expect(header.querySelector("h1")).toHaveTextContent("Outbox");
    expect(header).toHaveTextContent("The sending queue.");
    expect(screen.getByRole("button", { name: "Refresh" }).parentElement).toHaveClass("extra-actions");
  });

  it("ButtonLink is a real link with the given address", () => {
    render(<ButtonLink href="/campaigns/new" variant="primary">New campaign</ButtonLink>);

    expect(screen.getByRole("link", { name: "New campaign" })).toHaveAttribute("href", "/campaigns/new");
  });

  it("BANDED_TABLE_CLASS is a non-empty class name pages can add to a table", () => {
    expect(BANDED_TABLE_CLASS.length).toBeGreaterThan(0);
  });
});
