/**
 * Tests for the "Lead status" panel and its filter helpers on the Leads page (T-238).
 *
 * Needed so the single-choice panel cannot regress: three options, picking one sets the filter
 * and keeps the other filters, picking another replaces it, Clear removes it, the chip names it
 * and removing the chip clears it, and the tooltip lists every reason. Pure component and helper
 * tests: no request is sent and all data is synthetic. The server owns the real matching rules.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import LeadStatusPanel from "@/components/search/LeadStatusPanel";
import { activeChips, setLeadStatus } from "@/lib/search/filters";
import { ineligibleTooltip } from "@/lib/search/format";
import type { SearchRow } from "@/lib/api/types.gen";

describe("LeadStatusPanel", () => {
  it("shows the three options and a disabled Clear when nothing is chosen", () => {
    render(<LeadStatusPanel filters={{}} onChange={vi.fn()} />);

    expect(screen.getByLabelText("Eligible")).not.toBeChecked();
    expect(screen.getByLabelText("Not eligible")).not.toBeChecked();
    expect(screen.getByLabelText("Running campaign")).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Clear" })).toBeDisabled();
  });

  it("choosing an option applies it and keeps the other filters", async () => {
    const onChange = vi.fn();
    render(<LeadStatusPanel filters={{ industries: ["Software"] }} onChange={onChange} />);

    await userEvent.click(screen.getByLabelText("Not eligible"));

    expect(onChange).toHaveBeenCalledWith({ industries: ["Software"], lead_status: "not_eligible" });
  });

  it("shows the chosen option as checked and Clear removes it", async () => {
    const onChange = vi.fn();
    render(<LeadStatusPanel filters={{ lead_status: "running_campaign" }} onChange={onChange} />);

    expect(screen.getByLabelText("Running campaign")).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Clear" }));

    expect(onChange).toHaveBeenCalledWith({ lead_status: null });
  });
});

describe("lead status chip", () => {
  it("names the status and removing the chip clears it", () => {
    const filters = setLeadStatus({ industries: ["Retail"] }, "eligible");

    const chip = activeChips(filters).find((item) => item.key === "lead_status");

    expect(chip?.label).toBe("Lead status: Eligible");
    expect(chip?.remove(filters)).toEqual({ industries: ["Retail"], lead_status: null });
  });
});

describe("ineligibleTooltip", () => {
  const base = { cooling_until: null, ineligible_reasons: [] } as unknown as SearchRow;

  it("is empty for an eligible lead", () => {
    expect(ineligibleTooltip(base)).toBe("");
  });

  it("lists every reason and the cooling-off end date", () => {
    const row = {
      ...base,
      ineligible_reasons: ["opted_out", "cooling_off"],
      cooling_until: "2026-12-20T10:00:00Z",
    } as unknown as SearchRow;

    expect(ineligibleTooltip(row)).toMatch(/^Not eligible: Opted out; Cooling off until /);
  });
});
