/**
 * Tests for the sequence progress in the "Active campaign" column of the Leads table (T-248).
 *
 * Needed so the column keeps telling the truth: the campaign chip names the lead's progress
 * (Not started, First email sent, Follow-up 1 of 2 sent, Email sequence complete, Email sequence ended early),
 * the campaign end date moves into the tooltip, and the "Cooling period" chip shows only once the
 * sequence is over (never while it is still running). The table is rendered with synthetic rows;
 * the generated client is not involved.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ResultsTable from "@/components/search/ResultsTable";
import { NO_SELECTION } from "@/lib/search/selection";
import type { SearchRow } from "@/lib/api/types.gen";

/** A synthetic lead in a live campaign; pass overrides for the fields a test cares about. */
function row(overrides: Record<string, unknown> = {}): SearchRow {
  return {
    person_id: "p1",
    first_name: "Ada",
    last_name: "Doe",
    title: "CTO",
    seniority: null,
    city: "Pune",
    state: null,
    country: "India",
    company: null,
    primary_email: null,
    owner: null,
    last_contacted_at: null,
    flags: [],
    badges: [],
    active_campaign_id: "c1",
    active_campaign_name: "Q1 push",
    active_campaign_target_date: "2026-12-31",
    active_campaign_steps_sent: 0,
    active_campaign_steps_total: 3,
    active_campaign_sequence_finished: false,
    in_cooling_period: false,
    cooling_until: null,
    ineligible_reasons: [],
    ...overrides,
  } as unknown as SearchRow;
}

function renderRow(overrides: Record<string, unknown>) {
  render(
    <ResultsTable
      rows={[row(overrides)]}
      selection={NO_SELECTION}
      sort="name"
      direction="asc"
      onToggleRow={vi.fn()}
      onTogglePage={vi.fn()}
      onSort={vi.fn()}
    />,
  );
}

const COOLING = { in_cooling_period: true, cooling_until: "2027-01-20T10:00:00Z" };

describe("Active campaign column progress", () => {
  it("shows Not started before anything is sent, with the end date as the tooltip", () => {
    renderRow({});

    const chip = screen.getByRole("link", { name: "Q1 push · Not started" });
    expect(chip).toHaveAttribute("title", "Campaign ends 2026-12-31");
    expect(screen.queryByText(/Ends 2026/)).not.toBeInTheDocument();
  });

  it("shows First email sent after one email and hides the cooling chip while running", () => {
    renderRow({ active_campaign_steps_sent: 1, ...COOLING });

    expect(screen.getByRole("link", { name: "Q1 push · First email sent" })).toBeInTheDocument();
    expect(screen.queryByText(/Cooling period/)).not.toBeInTheDocument();
  });

  it("shows Follow-up 1 of 2 sent after two emails, still without the cooling chip", () => {
    renderRow({ active_campaign_steps_sent: 2, ...COOLING });

    expect(screen.getByRole("link", { name: "Q1 push · Follow-up 1 of 2 sent" })).toBeInTheDocument();
    expect(screen.queryByText(/Cooling period/)).not.toBeInTheDocument();
  });

  it("shows Email sequence complete with the cooling chip once all three are sent", () => {
    renderRow({ active_campaign_steps_sent: 3, active_campaign_sequence_finished: true, ...COOLING });

    expect(screen.getByRole("link", { name: "Q1 push · Email sequence complete" })).toBeInTheDocument();
    expect(screen.getByText(/Cooling period · until/)).toBeInTheDocument();
  });

  it("shows Email sequence ended early when the rest was cancelled, with the cooling chip only if cooling", () => {
    renderRow({ active_campaign_steps_sent: 1, active_campaign_sequence_finished: true, ...COOLING });

    expect(screen.getByRole("link", { name: "Q1 push · Email sequence ended early" })).toBeInTheDocument();
    expect(screen.getByText(/Cooling period · until/)).toBeInTheDocument();
  });

  it("ended early without a cooling period shows no cooling chip", () => {
    renderRow({ active_campaign_steps_sent: 1, active_campaign_sequence_finished: true });

    expect(screen.getByRole("link", { name: "Q1 push · Email sequence ended early" })).toBeInTheDocument();
    expect(screen.queryByText(/Cooling period/)).not.toBeInTheDocument();
  });

  it("a lead with no active campaign keeps its cooling chip", () => {
    renderRow({
      active_campaign_id: null,
      active_campaign_name: null,
      active_campaign_target_date: null,
      active_campaign_steps_sent: null,
      active_campaign_steps_total: null,
      active_campaign_sequence_finished: null,
      ...COOLING,
    });

    expect(screen.getByText(/Cooling period · until/)).toBeInTheDocument();
  });
});
