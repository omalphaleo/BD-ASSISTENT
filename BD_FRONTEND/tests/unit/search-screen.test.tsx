/**
 * Component tests for the Leads search screen (task M3-A3).
 *
 * Needed so the screen's behaviour cannot regress unnoticed: loading, empty, error and 403
 * states, paging and sorting calls, the filter panel and chips, row rendering (badges, the exact
 * lead link, hostile text shown as text), selection, "select all matching" and the disabled
 * "Add to campaign" button. The generated API client is faked, so no request is sent, and every
 * lead below is synthetic. "Add to campaign" is enabled by M4-B2 and hands the selection to the
 * campaign wizard (see the tests at the end of the selection group).
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ActiveFilterChips from "@/components/search/ActiveFilterChips";
import SearchScreen from "@/components/search/SearchScreen";

// Stand-ins created with vi.hoisted so the vi.mock factory below can use them.
const { searchMock, optionsMock, listSegmentsMock, pushMock } = vi.hoisted(() => ({
  searchMock: vi.fn(),
  optionsMock: vi.fn(),
  listSegmentsMock: vi.fn(),
  pushMock: vi.fn(),
}));

// "Add to campaign" opens the wizard through the router.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: pushMock }) }));
// Only a rep sees "Add to campaign"; the role is switchable for the tests below.
const auth = vi.hoisted(() => ({ role: "rep" }));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: auth.role }) }));

// The screen also mounts the segments panel (M3-A4); here it only needs to see an empty list.
// Segment behaviour is tested in search-segments.test.tsx.
vi.mock("@/lib/api/sdk.gen", () => ({
  searchLeadsSearchLeadsPost: searchMock,
  getFilterOptionsSearchFilterOptionsGet: optionsMock,
  listSegmentsSegmentsGet: listSegmentsMock,
  createSegmentSegmentsPost: vi.fn(),
  updateSegmentSegmentsSegmentIdPatch: vi.fn(),
  deleteSegmentSegmentsSegmentIdDelete: vi.fn(),
}));

/** A synthetic result row; pass overrides for the fields a test cares about. */
function row(id: string, overrides: Record<string, unknown> = {}) {
  return {
    person_id: id,
    first_name: `First${id}`,
    last_name: "Last",
    title: "CFO",
    seniority: null,
    city: "Pune",
    state: null,
    country: "India",
    company: { id: "c1", name: "Acme", industry: "Pharma", employee_count: 50, hq_city: null, hq_state: null, hq_country: null },
    primary_email: { address: `${id}@acme.example`, verification_status: "verified" },
    owner: null,
    last_contacted_at: null,
    flags: [],
    badges: [],
    ...overrides,
  };
}

/** A successful search answer holding the given rows. */
function answer(items: unknown[], total = items.length) {
  return { data: { items, total, limit: 50, offset: 0 }, response: { status: 200 } };
}

/** An answer with no data, as the generated client returns for an error status. */
function failure(status: number) {
  return { error: {}, response: { status } };
}

const OPTIONS = {
  industries: ["Pharma", "Banking"],
  countries: [],
  states: [],
  cities: [],
  funding_stages: [],
  technologies: [],
  size_bands: ["smb"],
  flags: ["qualified"],
  truncated: [],
};

/** The seven checkbox sections start folded: opens them, then (optionally) the named section. */
async function openFilters(section?: RegExp) {
  const toggle = screen.getByRole("button", { name: "Filter By" });
  if (toggle.getAttribute("aria-expanded") !== "true") await userEvent.click(toggle);
  if (section) await userEvent.click(await screen.findByRole("button", { name: section }));
}

beforeEach(() => {
  vi.resetAllMocks();
  optionsMock.mockResolvedValue({ data: OPTIONS, response: { status: 200 } });
  listSegmentsMock.mockResolvedValue({ data: { items: [] }, response: { status: 200 } });
});

describe("SearchScreen", () => {
  it("shows a loading note, then the leads with name links, badges and flags", async () => {
    searchMock.mockResolvedValue(
      answer([row("1", { badges: ["replied", "opted_out"], flags: ["qualified"] })]),
    );
    render(<SearchScreen />);
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    const link = await screen.findByRole("link", { name: "First1 Last" });
    expect(link).toHaveAttribute("href", "/leads/1");
    expect(screen.getByText("Replied")).toBeInTheDocument();
    expect(screen.getByText("Opted out")).toBeInTheDocument();
    // Flag badges are only in the results table (the panel has no flag controls any more).
    expect(within(screen.getByRole("table")).getByText("Qualified")).toBeInTheDocument();
    expect(screen.getByText("Unassigned")).toBeInTheDocument();
  });

  it("renders a hostile name as plain text, not as HTML", async () => {
    searchMock.mockResolvedValue(answer([row("1", { first_name: "<img src=x onerror=alert(1)>" })]));
    const { container } = render(<SearchScreen />);
    expect(await screen.findByText(/<img src=x onerror=alert\(1\)>/)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("shows an empty message when nothing matches", async () => {
    searchMock.mockResolvedValue(answer([]));
    render(<SearchScreen />);
    expect(await screen.findByText("No leads match these filters.")).toBeInTheDocument();
  });

  it("shows the permission message for a 403 and retries on request", async () => {
    searchMock.mockResolvedValueOnce(failure(403)).mockResolvedValueOnce(answer([row("1")]));
    render(<SearchScreen />);
    expect(await screen.findByRole("alert")).toHaveTextContent("do not have permission");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("link", { name: "First1 Last" })).toBeInTheDocument();
  });

  it("sends the first search with no filters, the default order and 100 per page", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    expect(searchMock).toHaveBeenCalledWith({
      body: { filters: {}, sort: "name", direction: "asc", limit: 100, offset: 0 },
    });
  });

  it("clicking a sort header re-sorts, and a second click flips the direction", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("button", { name: "Company" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ sort: "company", direction: "asc" }),
      }),
    );
    // The header now carries an arrow ("Company ▲"); /Company/ alone would also match the
    // "Company size" filter section once the filter options have loaded.
    await userEvent.click(screen.getByRole("button", { name: /^Company [▲▼]$/ }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ sort: "company", direction: "desc" }),
      }),
    );
  });

  it("Next asks for offset 100 and Previous goes back; both disable at the ends", async () => {
    searchMock.mockResolvedValue(answer([row("1")], 120));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    expect(screen.getByText(/Page 1 of 2/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({ body: expect.objectContaining({ offset: 100 }) }),
    );
    await userEvent.click(await screen.findByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({ body: expect.objectContaining({ offset: 0 }) }),
    );
  });

  it("ticking a filter does not search until Apply; Apply sends it and shows a removable chip", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const callsBefore = searchMock.mock.calls.length;
    await openFilters(/^Industry/);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Pharma" }));
    expect(searchMock.mock.calls.length).toBe(callsBefore);

    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ filters: expect.objectContaining({ industries: ["Pharma"] }) }),
      }),
    );
    await userEvent.click(await screen.findByRole("button", { name: "Remove filter Industry: Pharma" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ filters: expect.objectContaining({ industries: [] }) }),
      }),
    );
  });

  it("a reversed revenue range shows a message and sends no search", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const callsBefore = searchMock.mock.calls.length;
    await openFilters(/^Annual revenue/);
    await userEvent.type(screen.getByLabelText("Minimum revenue"), "900");
    await userEvent.type(screen.getByLabelText("Maximum revenue"), "100");
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("must not exceed");
    expect(searchMock.mock.calls.length).toBe(callsBefore);
  });

  it("Select all is always offered, selects every matching lead and updates the count", async () => {
    searchMock.mockResolvedValue(answer([row("1"), row("2")], 120));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    expect(screen.getByRole("button", { name: "Add to campaign" })).toBeDisabled();

    // Offered with nothing ticked, at the far right of the bar (after the campaign button).
    const selectAll = screen.getByRole("button", { name: "Select all" });
    expect(selectAll).toBeEnabled();
    expect(screen.getByRole("status").lastElementChild).toBe(selectAll);
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all leads on this page" }));
    expect(screen.getByRole("status")).toHaveTextContent("2 selected");
    await userEvent.click(selectAll);
    expect(screen.getByRole("status")).toHaveTextContent("120 selected");
    expect(screen.getByRole("checkbox", { name: "Select First1 Last" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add to campaign" })).toBeEnabled();
    expect(selectAll).toBeDisabled();

    await userEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(screen.getByRole("status")).toHaveTextContent("0 selected");
  });

  it("Add to campaign passes the applied filters and the ticked ids to the wizard", async () => {
    searchMock.mockResolvedValue(answer([row("1"), row("2")], 2));
    pushMock.mockReset();
    window.sessionStorage.clear();
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("checkbox", { name: "Select First2 Last" }));
    await userEvent.click(screen.getByRole("button", { name: "Add to campaign" }));

    expect(pushMock).toHaveBeenCalledWith("/campaigns/new");
    expect(JSON.parse(window.sessionStorage.getItem("alphaleo.campaign-handoff") ?? "null")).toEqual({
      filters: {},
      personIds: ["2"],
      count: 1,
    });
  });

  it("Add to campaign with 'select all matching' passes the filters and no ids", async () => {
    searchMock.mockResolvedValue(answer([row("1"), row("2")], 120));
    pushMock.mockReset();
    window.sessionStorage.clear();
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all leads on this page" }));
    await userEvent.click(screen.getByRole("button", { name: "Select all" }));
    await userEvent.click(screen.getByRole("button", { name: "Add to campaign" }));

    expect(pushMock).toHaveBeenCalledWith("/campaigns/new");
    expect(JSON.parse(window.sessionStorage.getItem("alphaleo.campaign-handoff") ?? "null")).toEqual({
      filters: {},
      personIds: null,
      count: 120,
    });
  });

  it("hides Add to campaign for an admin and a manager: only a rep creates campaigns", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    for (const role of ["admin", "manager"]) {
      auth.role = role;
      const { unmount } = render(<SearchScreen />);
      await screen.findByRole("link", { name: "First1 Last" });
      expect(screen.queryByRole("button", { name: "Add to campaign" })).not.toBeInTheDocument();
      unmount();
    }
    auth.role = "rep";
  });

  it("applying new filters clears the selection", async () => {
    searchMock.mockResolvedValue(answer([row("1"), row("2")], 2));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("checkbox", { name: "Select First1 Last" }));
    expect(screen.getByRole("status")).toHaveTextContent("1 selected");

    await openFilters(/^Industry/);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Pharma" }));
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    const bar = await screen.findByRole("status");
    await waitFor(() => expect(within(bar).getByText(/0 selected/)).toBeInTheDocument());
  });

  it("the filter panel has no status-flag controls, even when the server lists flags", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Industry/);
    await screen.findByRole("checkbox", { name: "Pharma" });
    const panel = screen.getByRole("form", { name: "Search filters" });
    for (const label of ["Existing customer", "In conversation", "Partner", "Competitor", "Qualified", "Handed off to sales"]) {
      expect(within(panel).queryByLabelText(label)).not.toBeInTheDocument();
    }
    // The other controls are still there.
    expect(within(panel).getByLabelText("Uses Salesforce")).toBeInTheDocument();
    expect(within(panel).getByLabelText("Uses Salesforce")).toBeInTheDocument();
  });

  it("an applied flag filter still shows as a removable chip, so none applies invisibly", async () => {
    const onChange = vi.fn();
    render(<ActiveFilterChips filters={{ flags_include: ["qualified"], flags_exclude: ["partner"] }} onChange={onChange} />);
    expect(screen.getByRole("button", { name: "Remove filter Flag: Qualified" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove filter Not flagged: Partner" }));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ flags_exclude: [] }));
  });

  it("several filter sections combine in one search; a section Clear unticks only that section", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Industry/);
    await userEvent.click(screen.getByRole("button", { name: /^Company size/ }));
    await userEvent.click(await screen.findByRole("checkbox", { name: "Pharma" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Banking" }));
    await userEvent.click(screen.getByRole("checkbox", { name: /^SMB/ }));
    expect(screen.getByText("2 selected")).toBeInTheDocument();

    // Clear on Industry leaves the Company size tick alone.
    await userEvent.click(screen.getByRole("button", { name: "Clear Industry selection" }));
    expect(screen.getByRole("checkbox", { name: "Pharma" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: /^SMB/ })).toBeChecked();

    await userEvent.click(screen.getByRole("checkbox", { name: "Pharma" }));
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({
          filters: expect.objectContaining({ industries: ["Pharma"], size_bands: ["smb"] }),
        }),
      }),
    );
    expect(await screen.findByRole("button", { name: "Remove filter Industry: Pharma" })).toBeInTheDocument();
  });

  it("ten sections fold behind the Filters heading; Salesforce, the toggles and Apply stay visible", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const toggle = screen.getByRole("button", { name: "Filter By" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    const folded = [/^Industry/, /^Company size/, /^Job title/, /^Company name/, /^Annual revenue/];
    for (const name of folded) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    // These are not part of the fold and are shown whether it is open or not.
    expect(screen.getByLabelText("Uses Salesforce")).toBeInTheDocument();
    // Taken off the screen (T-207); their filter logic is untouched.
    for (const label of ["Eligible only", "Show opted-out"]) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }
    expect(screen.getByRole("button", { name: "Apply filters" })).toBeInTheDocument();

    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    for (const name of folded) {
      expect(await screen.findByRole("button", { name })).toHaveAttribute("aria-expanded", "false");
    }
    // Sections are listed folded: no option or input is shown until its own heading is clicked.
    expect(screen.queryByRole("checkbox", { name: "Pharma" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Minimum revenue")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Industry/ }));
    expect(screen.getByRole("checkbox", { name: "Pharma" })).toBeInTheDocument();

    await userEvent.click(toggle);
    expect(screen.queryByRole("button", { name: /^Industry/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Uses Salesforce")).toBeInTheDocument();
  });

  it("job title terms and annual revenue are kept while folded and sent together on Apply", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    await userEvent.type(screen.getByRole("textbox", { name: /^Job title/ }), "CFO");
    await userEvent.click(screen.getByRole("button", { name: "Add job title" }));
    expect(screen.getByRole("button", { name: "Remove job title CFO" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Annual revenue/ }));
    await userEvent.type(screen.getByLabelText("Minimum revenue"), "5");
    await userEvent.type(screen.getByLabelText("Maximum revenue"), "50");

    // Fold the whole group, then Apply: nothing typed is lost.
    await userEvent.click(screen.getByRole("button", { name: "Filter By" }));
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({
          filters: expect.objectContaining({ titles: ["CFO"], revenue_min: 5, revenue_max: 50 }),
        }),
      }),
    );
  });

  it("Uses Salesforce sits in its own Prospects card, apart from the foldable Filters card", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const filters = screen.getByRole("region", { name: "Filter options" });
    const prospects = screen.getByRole("region", { name: "Prospect filters" });
    expect(within(prospects).getByText("Prospects Uses Salesforce")).toBeInTheDocument();
    expect(within(prospects).getByLabelText("Uses Salesforce")).toBeInTheDocument();
    expect(within(filters).queryByLabelText("Uses Salesforce")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Eligible only")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Show opted-out")).not.toBeInTheDocument();
    // Apply and Clear all belong to the whole form, under both cards.
    const form = screen.getByRole("form", { name: "Search filters" });
    const apply = within(form).getByRole("button", { name: "Apply filters" });
    expect(filters).not.toContainElement(apply);
    expect(prospects).not.toContainElement(apply);

    // The Prospects card does not fold with the Filters card, and its choice is sent on Apply.
    await userEvent.click(screen.getByRole("button", { name: "Filter By" }));
    await userEvent.selectOptions(within(prospects).getByLabelText("Uses Salesforce"), "true");
    await userEvent.click(apply);
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ filters: expect.objectContaining({ uses_salesforce: true }) }),
      }),
    );
  });
});
