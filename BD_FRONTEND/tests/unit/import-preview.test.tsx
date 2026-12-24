/**
 * Component tests for the preview and estimate step of the import wizard (task M2-A2 UI).
 *
 * Needed so cell warnings, the estimate numbers, blocking issues and the "Start import" button
 * (enabled in M2-A4 UI: start call, refusal message, disabled when blocked) cannot regress. The generated API functions are faked; data is synthetic.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import PreviewStep from "@/components/import/PreviewStep";

const mocks = vi.hoisted(() => ({ preview: vi.fn(), estimate: vi.fn(), start: vi.fn() }));

vi.mock("@/lib/api-client", () => ({}));
vi.mock("@/lib/api/sdk.gen", () => ({
  readPreviewImportsImportIdPreviewGet: mocks.preview,
  readEstimateImportsImportIdEstimateGet: mocks.estimate,
  startImportProcessingImportsImportIdStartPost: mocks.start,
}));

const PREVIEW = {
  rows: [
    { row_number: 2, values: { email: "a@example.test", employees: null }, warnings: [{ field: "employees", code: "not_an_integer" }] },
  ],
};
const ESTIMATE = {
  rows_total: 120,
  rows_without_email: 3,
  rows_without_first_name: 5,
  warning_counts: { employees: 2 },
  unmapped_columns: [{ column_index: 4, source_header: "Notes" }],
  blocking_issues: [],
  can_start: true,
};

beforeEach(() => {
  vi.resetAllMocks();
  mocks.preview.mockResolvedValue({ data: PREVIEW, response: { status: 200 } });
  mocks.estimate.mockResolvedValue({ data: ESTIMATE, response: { status: 200 } });
});

describe("PreviewStep", () => {
  it("shows rows, a readable cell warning, the estimate and the unmapped columns", async () => {
    const user = userEvent.setup();
    render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={vi.fn()} />);

    expect(await screen.findByText("a@example.test")).toBeInTheDocument();
    // The preview opens on the core lead fields only; "employees" (the cell with the warning)
    // is shown after switching to all mapped fields.
    await user.click(screen.getByRole("button", { name: "Mapped fields" }));
    expect(screen.getByText(/Not a whole number/)).toBeInTheDocument();
    expect(screen.getByText("120 rows in the file")).toBeInTheDocument();
    expect(screen.getByText("3 rows without an email")).toBeInTheDocument();
    expect(screen.getByText(/Not mapped \(kept in the raw rows\): Notes/)).toBeInTheDocument();
  });

  it("gives email and company name a wider column than the names", async () => {
    const values = { first_name: "Ann", last_name: "Lee", company_name: "Example Ltd", email: "a@example.test" };
    mocks.preview.mockResolvedValue({
      data: { rows: [{ row_number: 2, values, warnings: [] }] },
      response: { status: 200 },
    });
    const { container } = render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={vi.fn()} />);
    await screen.findByText("a@example.test");

    // One <col> per column after the row number, in the core order.
    const widths = [...container.querySelectorAll("col")].slice(1).map((col) => parseFloat(col.style.width));
    const [first, last, company, email] = widths;
    expect(first).toBe(last);
    expect(company).toBeGreaterThan(first);
    expect(email).toBeGreaterThan(first);
    expect(widths.reduce((sum, width) => sum + width, 0)).toBeCloseTo(100);
  });

  it("cut text gets a tooltip and a tab stop; text that fits gets neither", async () => {
    // jsdom does no layout: pretend only the email is wider than its column.
    const scroll = vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockImplementation(function (
      this: HTMLElement,
    ) {
      return this.textContent === "a@example.test" ? 200 : 0;
    });
    mocks.preview.mockResolvedValue({
      data: { rows: [{ row_number: 2, values: { email: "a@example.test", city: "Pune" }, warnings: [] }] },
      response: { status: 200 },
    });
    render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={vi.fn()} />);

    const email = await screen.findByText("a@example.test");
    expect(email).toHaveAttribute("title", "a@example.test");
    expect(email).toHaveAttribute("tabindex", "0");
    expect(screen.getByText("Pune")).not.toHaveAttribute("title");
    expect(screen.getByText("Pune")).not.toHaveAttribute("tabindex");
    scroll.mockRestore();
  });

  it("start import: calls the server and tells the host once it started", async () => {
    mocks.start.mockResolvedValue({ data: { status: "processing" }, response: { status: 202 } });
    const onStarted = vi.fn();
    const user = userEvent.setup();
    render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={onStarted} />);

    await user.click(await screen.findByRole("button", { name: "Start import" }));

    expect(mocks.start).toHaveBeenCalledWith({ path: { import_id: "i" } });
    expect(onStarted).toHaveBeenCalled();
  });

  it("start import refused: shows the server's message and stays on the step", async () => {
    mocks.start.mockResolvedValue({
      error: { detail: "Only the uploader can start this import.", code: "not_startable" },
      response: { status: 409 },
    });
    const onStarted = vi.fn();
    const user = userEvent.setup();
    render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={onStarted} />);

    await user.click(await screen.findByRole("button", { name: "Start import" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Only the uploader");
    expect(onStarted).not.toHaveBeenCalled();
  });

  it("start import: disabled while the server's estimate says it cannot start", async () => {
    mocks.estimate.mockResolvedValue({
      data: { ...ESTIMATE, can_start: false, blocking_issues: ["email_not_mapped"] },
      response: { status: 200 },
    });
    render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={vi.fn()} />);
    await screen.findByText("Preview and estimate");

    expect(screen.getByRole("button", { name: "Start import" })).toBeDisabled();
  });

  it("blocking issue from the server: shown as readable text", async () => {
    mocks.estimate.mockResolvedValue({
      data: { ...ESTIMATE, can_start: false, blocking_issues: ["email_not_mapped"] },
      response: { status: 200 },
    });
    render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={vi.fn()} />);

    expect(await screen.findByText(/No column is mapped to Email/)).toBeInTheDocument();
  });

  it("Back to mapping: calls onBack", async () => {
    const onBack = vi.fn();
    const user = userEvent.setup();
    render(<PreviewStep importId="i" onBack={onBack} onStarted={vi.fn()} />);
    await user.click(await screen.findByRole("button", { name: "Back to mapping" }));

    expect(onBack).toHaveBeenCalled();
  });

  it("preview refused: shows the server's fixed message", async () => {
    mocks.preview.mockResolvedValue({
      error: { detail: "Save the mapping first.", code: "mapping_not_saved" },
      response: { status: 409 },
    });
    render(<PreviewStep importId="i" onBack={vi.fn()} onStarted={vi.fn()} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Save the mapping first.");
  });
});
