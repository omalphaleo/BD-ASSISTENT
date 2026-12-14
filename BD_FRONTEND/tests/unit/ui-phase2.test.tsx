/**
 * Unit tests for the shared components added in the Phase 2 UI overhaul (T-204).
 *
 * Needed so Tooltip, TruncatedText, IconButton, PageHeader (back link), SegmentedControl, FormField,
 * Dialog, ConfirmDialog, StatCard, Accordion, ErrorState, Toast, AiSuggestion, TestModeBanner,
 * DataTable and the Badge and Button variants keep the accessibility behaviour every page relies on
 * (keyboard, focus, names, announcements). No API is called; all data is synthetic.
 */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import Accordion from "@/components/ui/Accordion";
import AiSuggestion from "@/components/ui/AiSuggestion";
import Badge from "@/components/ui/Badge";
import Button from "@/components/ui/Button";
import ConfirmDialog from "@/components/ui/ConfirmDialog";
import DataTable, { type Column, type SortState } from "@/components/ui/DataTable";
import Dialog from "@/components/ui/Dialog";
import ErrorState from "@/components/ui/ErrorState";
import FormField, { useUnsavedChangesWarning } from "@/components/ui/FormField";
import IconButton from "@/components/ui/IconButton";
import PageHeader from "@/components/ui/PageHeader";
import SegmentedControl from "@/components/ui/SegmentedControl";
import StatCard from "@/components/ui/StatCard";
import TestModeBanner from "@/components/ui/TestModeBanner";
import { ToastProvider, useToast } from "@/components/ui/Toast";
import Tooltip from "@/components/ui/Tooltip";

describe("Button and Badge variants", () => {
  it("Button accepts the warning variant and stays a real button", () => {
    render(<Button variant="warning">Pause for review</Button>);
    expect(screen.getByRole("button", { name: "Pause for review" })).toBeEnabled();
  });

  it("Badge always shows text and accepts the brief's tone names", () => {
    render(
      <>
        <Badge tone="success">Running</Badge>
        <Badge tone="warning">Paused</Badge>
        <Badge tone="danger">Failed</Badge>
        <Badge tone="info">Ready</Badge>
        <Badge>Draft</Badge>
      </>,
    );
    for (const text of ["Running", "Paused", "Failed", "Ready", "Draft"]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
  });
});

describe("Tooltip and IconButton", () => {
  it("opens on keyboard focus, is linked with aria-describedby and closes on Escape", async () => {
    const user = userEvent.setup();
    render(
      <Tooltip text="Full value">
        <button type="button">Trigger</button>
      </Tooltip>,
    );
    await user.tab();
    const tip = screen.getByRole("tooltip");
    expect(tip).toHaveTextContent("Full value");
    expect(screen.getByRole("button", { name: "Trigger" })).toHaveAttribute("aria-describedby", tip.id);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("IconButton has an accessible name and shows it as a tooltip on hover", async () => {
    const user = userEvent.setup();
    render(
      <IconButton label="Clear search">
        <svg aria-hidden="true" />
      </IconButton>,
    );
    const button = screen.getByRole("button", { name: "Clear search" });
    await user.hover(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Clear search");
  });
});

describe("PageHeader", () => {
  it("shows the back link first, then the title, then the tabs", () => {
    render(
      <PageHeader
        back={{ href: "/campaigns", label: "Back to campaigns" }}
        title="Q1 push"
        tabs={<nav aria-label="Sections">tabs</nav>}
      />,
    );
    const back = screen.getByRole("link", { name: /Back to campaigns/ });
    const title = screen.getByRole("heading", { level: 1 });
    const tabs = screen.getByRole("navigation", { name: "Sections" });
    expect(back).toHaveAttribute("href", "/campaigns");
    expect(back.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(title.compareDocumentPosition(tabs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("SegmentedControl", () => {
  it("is a radio group where arrow keys move and select, with one tab stop", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <SegmentedControl
        label="View"
        value="a"
        onChange={onChange}
        options={[
          { id: "a", label: "Cards" },
          { id: "b", label: "Table", count: 1200 },
        ]}
      />,
    );
    expect(screen.getByRole("radiogroup", { name: "View" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Cards" })).toBeChecked();
    expect(screen.getByRole("radio", { name: /Table/ })).toHaveTextContent("1,200");
    await user.tab();
    await user.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenCalledWith("b");
  });
});

describe("FormField", () => {
  it("links label, help and error to the control and marks it required", () => {
    render(
      <FormField label="Subject" required help="Up to 60 characters" error="Subject is required">
        <input />
      </FormField>,
    );
    const input = screen.getByLabelText(/Subject/);
    expect(input).toBeRequired();
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("alert")).toHaveTextContent("Subject is required");
    expect(input.getAttribute("aria-describedby")).toContain(screen.getByRole("alert").id);
    // Help is replaced by the error, so the two never compete.
    expect(screen.queryByText("Up to 60 characters")).not.toBeInTheDocument();
  });

  it("shows help text when there is no error", () => {
    render(
      <FormField label="Name" help="As on the lead">
        <input />
      </FormField>,
    );
    expect(screen.getByLabelText("Name")).toHaveAccessibleDescription("As on the lead");
  });

  it("useUnsavedChangesWarning asks the browser to confirm leaving only while dirty", () => {
    function Probe({ dirty }: { dirty: boolean }) {
      useUnsavedChangesWarning(dirty);
      return null;
    }
    const { rerender } = render(<Probe dirty={false} />);
    const clean = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(clean);
    expect(clean.defaultPrevented).toBe(false);

    rerender(<Probe dirty />);
    const dirty = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirty);
    expect(dirty.defaultPrevented).toBe(true);
  });
});

describe("Dialog and ConfirmDialog", () => {
  function Harness({ onClose }: { onClose?: () => void }) {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button type="button" onClick={() => setOpen(true)}>
          Open
        </button>
        {open && (
          <Dialog
            title="New segment"
            onClose={() => {
              onClose?.();
              setOpen(false);
            }}
            footer={<Button onClick={() => setOpen(false)}>Done</Button>}
          >
            <input aria-label="Name" />
          </Dialog>
        )}
      </>
    );
  }

  it("moves focus in, traps Tab, closes on Escape and gives focus back to the opener", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Open" });
    await user.click(opener);

    const dialog = screen.getByRole("dialog", { name: "New segment" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(within(dialog).getByLabelText("Name")).toHaveFocus();

    await user.tab(); // to "Done"
    expect(within(dialog).getByRole("button", { name: "Done" })).toHaveFocus();
    await user.tab(); // wraps back to the first control instead of leaving the dialog
    expect(within(dialog).getByLabelText("Name")).toHaveFocus();
    await user.tab({ shift: true }); // and backwards
    expect(within(dialog).getByRole("button", { name: "Done" })).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("ConfirmDialog names what is affected, puts Cancel first and runs only on confirm", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(
      <ConfirmDialog
        title="Remove lead?"
        confirmLabel="Remove lead"
        onConfirm={onConfirm}
        onCancel={onCancel}
      >
        Jane Doe will be removed from Q1 push.
      </ConfirmDialog>,
    );
    const dialog = screen.getByRole("alertdialog", { name: "Remove lead?" });
    expect(dialog).toHaveTextContent("Jane Doe will be removed from Q1 push.");
    const buttons = within(dialog).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual(["Cancel", "Remove lead"]);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Remove lead" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("an alert dialog does not close when the backdrop is clicked", () => {
    const onCancel = vi.fn();
    render(
      <ConfirmDialog title="Delete?" confirmLabel="Delete" onConfirm={vi.fn()} onCancel={onCancel}>
        x
      </ConfirmDialog>,
    );
    const backdrop = screen.getByRole("alertdialog").parentElement as HTMLElement;
    fireEvent.mouseDown(backdrop);
    expect(onCancel).not.toHaveBeenCalled();
  });
});

describe("StatCard, Accordion and ErrorState", () => {
  it("StatCard formats numbers with thousands separators", () => {
    render(<StatCard label="Leads" value={5868} hint="in 3 campaigns" />);
    expect(screen.getByText("5,868")).toBeInTheDocument();
    expect(screen.getByText("Leads")).toBeInTheDocument();
  });

  it("Accordion toggles from the whole header and reports aria-expanded", async () => {
    const user = userEvent.setup();
    render(
      <Accordion title="Settings" summary="3 items">
        <p>Body text</p>
      </Accordion>,
    );
    const header = screen.getByRole("button", { name: /Settings/ });
    expect(header).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Body text")).not.toBeInTheDocument();
    await user.click(screen.getByText("3 items")); // a click on the summary, not the chevron
    expect(header).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Body text")).toBeInTheDocument();
  });

  it("ErrorState is announced and Retry calls the handler", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    render(<ErrorState message="The list could not be loaded." onRetry={onRetry} />);
    expect(screen.getByRole("alert")).toHaveTextContent("The list could not be loaded.");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe("Toast", () => {
  function Trigger() {
    const notify = useToast();
    return (
      <>
        <button type="button" onClick={() => notify("Saved")}>
          Save
        </button>
        <button type="button" onClick={() => notify("Could not save", "error")}>
          Fail
        </button>
      </>
    );
  }

  it("announces success politely and errors as alerts, and Dismiss removes it", async () => {
    const user = userEvent.setup();
    render(
      <ToastProvider>
        <Trigger />
      </ToastProvider>,
    );
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByRole("status")).toHaveTextContent("Saved");
    await user.click(screen.getByRole("button", { name: "Fail" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Could not save");
    await user.click(within(screen.getByRole("alert")).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("a success toast closes itself after a few seconds", () => {
    vi.useFakeTimers();
    try {
      render(
        <ToastProvider>
          <Trigger />
        </ToastProvider>,
      );
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(screen.getByRole("status")).toBeInTheDocument();
      act(() => {
        vi.advanceTimersByTime(6100);
      });
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("useToast outside a provider is a harmless no-op", async () => {
    const user = userEvent.setup();
    render(<Trigger />);
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});

describe("AiSuggestion", () => {
  it("leaves the text alone until Accept, and Discard drops the suggestion", async () => {
    const user = userEvent.setup();
    function Field() {
      const [text, setText] = useState("My own subject");
      const [suggestion, setSuggestion] = useState<string | null>("A sharper subject");
      return (
        <>
          <p data-testid="current">{text}</p>
          {suggestion && (
            <AiSuggestion
              suggestion={suggestion}
              onAccept={() => {
                setText(suggestion);
                setSuggestion(null);
              }}
              onDiscard={() => setSuggestion(null)}
            />
          )}
        </>
      );
    }
    const { unmount } = render(<Field />);
    expect(screen.getByTestId("current")).toHaveTextContent("My own subject");
    expect(screen.getByRole("region", { name: "AI suggestion" })).toHaveTextContent("A sharper subject");

    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.getByTestId("current")).toHaveTextContent("My own subject");
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
    unmount();

    render(<Field />);
    await user.click(screen.getByRole("button", { name: "Accept" }));
    expect(screen.getByTestId("current")).toHaveTextContent("A sharper subject");
  });
});

describe("TestModeBanner", () => {
  it("shows only when test mode is known to be on", () => {
    const { rerender, container } = render(<TestModeBanner testMode />);
    expect(screen.getByRole("status")).toHaveTextContent("Test mode");
    rerender(<TestModeBanner testMode={false} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<TestModeBanner testMode={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("DataTable", () => {
  type Row = { id: string; name: string; leads: number };
  const columns: Column<Row>[] = [
    { key: "name", header: "Name", cell: (r) => r.name, sortable: true },
    { key: "leads", header: "Leads", cell: (r) => r.leads.toLocaleString("en-US"), align: "right", sortable: true },
  ];
  const rows: Row[] = [
    { id: "a", name: "Q1 push", leads: 5868 },
    { id: "b", name: "Q2 push", leads: 12 },
  ];

  it("sorts through the header buttons, announces aria-sort and right-aligns numbers", async () => {
    const user = userEvent.setup();
    const onSortChange = vi.fn();
    const sort: SortState = { key: "leads", direction: "desc" };
    render(
      <DataTable
        caption="Campaigns"
        columns={columns}
        rows={rows}
        rowId={(r) => r.id}
        sort={sort}
        onSortChange={onSortChange}
        noun={["campaign", "campaigns"]}
      />,
    );
    expect(screen.getByText("2 campaigns")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Leads/ })).toHaveAttribute("aria-sort", "descending");
    expect(screen.getByRole("columnheader", { name: /Name/ })).not.toHaveAttribute("aria-sort");
    expect(screen.getByText("5,868").closest("td")?.className).toMatch(/alignRight/);
    await user.click(screen.getByRole("button", { name: /Name/ }));
    expect(onSortChange).toHaveBeenCalledWith("name");
  });

  it("makes the first cell of a linked row a real link", () => {
    render(
      <DataTable
        caption="Campaigns"
        columns={columns}
        rows={rows}
        rowId={(r) => r.id}
        rowHref={(r) => `/campaigns/${r.id}`}
      />,
    );
    expect(screen.getByRole("link", { name: "Q1 push" })).toHaveAttribute("href", "/campaigns/a");
  });

  it("pages with Previous and Next and explains a disabled button", async () => {
    const user = userEvent.setup();
    const onPageChange = vi.fn();
    render(
      <DataTable
        caption="Campaigns"
        columns={columns}
        rows={rows}
        rowId={(r) => r.id}
        pagination={{ page: 1, pageSize: 2, total: 5868, onPageChange }}
      />,
    );
    expect(screen.getByText("1–2 of 5,868")).toBeInTheDocument();
    expect(screen.getByRole("spinbutton", { name: "Page" })).toHaveValue(1);
    expect(screen.getByText("of 2,934")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "First" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Previous" })).toHaveAttribute("title", "You are on the first page");
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(onPageChange).toHaveBeenCalledWith(2);
    await user.click(screen.getByRole("button", { name: "Last" }));
    expect(onPageChange).toHaveBeenLastCalledWith(2934);
  });

  it("shows the empty state the caller passes, and a skeleton while loading", () => {
    const { rerender } = render(
      <DataTable
        caption="Campaigns"
        columns={columns}
        rows={[]}
        rowId={(r) => r.id}
        empty={<p>No campaigns yet</p>}
      />,
    );
    expect(screen.getByText("No campaigns yet")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    rerender(<DataTable caption="Campaigns" columns={columns} rows={[]} rowId={(r) => r.id} loading />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
  });
});
