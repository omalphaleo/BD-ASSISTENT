/**
 * Tests for the Leads lead-status tabs (All, Eligible, Not eligible, Running campaign).
 *
 * Needed so the tabs cannot regress: each tab sends the right lead_status (All sends none), the
 * page heading follows the tab, the page address keeps it (?status=), a refresh restores it, the
 * Status tooltip still lists every reason, and the old Lead status panel and chip are gone. The
 * generated API client is faked, so no request is sent; all data is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { headingForStatus, statusFromQuery } from "@/components/search/LeadStatusTabs";
import SearchScreen from "@/components/search/SearchScreen";
import { activeChips, setLeadStatus } from "@/lib/search/filters";
import { ineligibleTooltip } from "@/lib/search/format";
import type { SearchRow } from "@/lib/api/types.gen";

// Stand-ins created with vi.hoisted so the vi.mock factory below can use them.
const { searchMock } = vi.hoisted(() => ({ searchMock: vi.fn() }));

// The screen reads ?status= through useSearchParams; the fake reads the test's current address.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: "rep" }) }));
// Only the calls the screen makes on load; segments and filter options just need empty answers.
vi.mock("@/lib/api/sdk.gen", () => ({
  searchLeadsSearchLeadsPost: searchMock,
  searchAssignedLeadsSearchAssignedPost: vi.fn(),
  getAssignableUsersImportsAssignableUsersGet: vi.fn().mockResolvedValue({ data: [], response: { status: 200 } }),
  getFilterOptionsSearchFilterOptionsGet: vi.fn().mockResolvedValue({
    data: { industries: [], countries: [], states: [], cities: [], funding_stages: [], technologies: [], size_bands: [], flags: [], truncated: [] },
    response: { status: 200 },
  }),
  listSegmentsSegmentsGet: vi.fn().mockResolvedValue({ data: { items: [] }, response: { status: 200 } }),
  // The screen loads the import picker list on mount; an empty history is enough here.
  // A plain function, not vi.fn(): the suite resets mocks between tests.
  listImportsImportsGet: async () => ({ data: { items: [] }, response: { status: 200 } }),
  createSegmentSegmentsPost: vi.fn(),
  updateSegmentSegmentsSegmentIdPatch: vi.fn(),
  deleteSegmentSegmentsSegmentIdDelete: vi.fn(),
}));

beforeEach(() => {
  searchMock.mockReset();
  searchMock.mockResolvedValue({ data: { items: [], total: 0, limit: 50, offset: 0 }, response: { status: 200 } });
  window.history.replaceState(null, "", "/leads");
});

/** The tab button with this label. */
const tab = (name: string) => screen.getByRole("button", { name });

describe("lead status tabs", () => {
  it("shows the four tabs, with All active and the Leads heading by default", async () => {
    render(<SearchScreen />);

    expect(tab("All")).toHaveAttribute("aria-current", "page");
    for (const name of ["Eligible", "Not eligible", "Running campaign"]) {
      expect(tab(name)).not.toHaveAttribute("aria-current");
    }
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Leads");
    await waitFor(() => expect(searchMock).toHaveBeenCalled());
    // lead_status is a filter: it lives inside body.filters, never at the top of the request.
    expect(searchMock.mock.calls[0][0].body.filters.lead_status ?? null).toBeNull();
    expect(searchMock.mock.calls[0][0].body).not.toHaveProperty("lead_status");
  });

  it("the tab bar sits below the page title and description (T-207, replaces T-262)", async () => {
    render(<SearchScreen />);
    await waitFor(() => expect(searchMock).toHaveBeenCalled());

    const bar = screen.getByRole("navigation", { name: "Lead status" });
    const title = screen.getByRole("heading", { level: 1 });

    expect(title.compareDocumentPosition(bar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it.each([
    ["Eligible", "eligible", "Eligible leads"],
    ["Not eligible", "not_eligible", "Not eligible leads"],
    ["Running campaign", "running_campaign", "Leads in running campaigns"],
  ])("%s tab sends lead_status, updates the heading and the address", async (label, status, heading) => {
    render(<SearchScreen />);
    await waitFor(() => expect(searchMock).toHaveBeenCalled());

    await userEvent.click(tab(label));

    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({
          filters: expect.objectContaining({ lead_status: status }),
          offset: 0,
        }),
      }),
    );
    expect(searchMock.mock.lastCall?.[0].body).not.toHaveProperty("lead_status");
    expect(tab(label)).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(heading);
    expect(window.location.search).toBe(`?status=${status}`);
  });

  it("the All tab clears the status and removes the address parameter", async () => {
    render(<SearchScreen />);
    await userEvent.click(tab("Eligible"));
    await userEvent.click(tab("All"));

    await waitFor(() => expect(searchMock.mock.lastCall?.[0].body.filters.lead_status ?? null).toBeNull());
    expect(window.location.search).toBe("");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Leads");
  });

  it("a page opened with ?status=not_eligible selects that tab and searches with it", async () => {
    window.history.replaceState(null, "", "/leads?status=not_eligible");
    render(<SearchScreen />);

    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({
          filters: expect.objectContaining({ lead_status: "not_eligible" }),
        }),
      }),
    );
    expect(tab("Not eligible")).toHaveAttribute("aria-current", "page");
    // The tab is part of the initial state: no unfiltered search runs first.
    expect(searchMock.mock.calls[0][0].body.filters.lead_status).toBe("not_eligible");
  });

  it("no longer renders the Lead status panel", () => {
    render(<SearchScreen />);

    expect(screen.queryByRole("radiogroup", { name: "Lead status" })).not.toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: "Running campaign" })).not.toBeInTheDocument();
  });
});

describe("tab helpers", () => {
  it("maps query values to statuses; absent or unknown means All", () => {
    expect(statusFromQuery("running_campaign")).toBe("running_campaign");
    expect(statusFromQuery(null)).toBeNull();
    expect(statusFromQuery("bogus")).toBeNull();
  });

  it("gives the sentence-case heading per status", () => {
    expect(headingForStatus(null)).toBe("Leads");
    expect(headingForStatus("not_eligible")).toBe("Not eligible leads");
  });

  it("the status is not shown as a filter chip any more", () => {
    expect(activeChips(setLeadStatus({}, "eligible")).some((chip) => chip.key === "lead_status")).toBe(false);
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
