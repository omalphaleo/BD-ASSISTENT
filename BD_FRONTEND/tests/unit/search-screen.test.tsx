/**
 * Component tests for the Leads search screen (task M3-A3).
 *
 * Needed so the screen's behaviour cannot regress unnoticed: loading, empty, error and 403
 * states, paging and sorting calls, the filter panel and chips, the Rep Assigned view and its
 * scoped status filtering, row rendering (assignment status,
 * badges, the exact lead link and hostile text shown as text), selection, "select all matching",
 * campaign handoff and manager/admin bulk assignment. The generated API client is faked, so no
 * request is sent, and every lead below is synthetic.
 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ActiveFilterChips from "@/components/search/ActiveFilterChips";
import SearchScreen from "@/components/search/SearchScreen";

// Stand-ins created with vi.hoisted so the vi.mock factory below can use them.
const {
  searchMock,
  assignedSearchMock,
  optionsMock,
  listSegmentsMock,
  pushMock,
  assignableUsersMock,
  assignOwnerMock,
} = vi.hoisted(() => ({
  searchMock: vi.fn(),
  assignedSearchMock: vi.fn(),
  optionsMock: vi.fn(),
  listSegmentsMock: vi.fn(),
  pushMock: vi.fn(),
  assignableUsersMock: vi.fn(),
  assignOwnerMock: vi.fn(),
}));

// "Add to campaign" opens the wizard through the router.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock }),
  useSearchParams: () => new URLSearchParams(), // no ?status= in these tests
}));
// Only a rep sees "Add to campaign"; the role is switchable for the tests below.
const auth = vi.hoisted(() => ({ role: "rep" }));
vi.mock("@/lib/auth-context", () => ({ useCurrentUser: () => ({ role: auth.role }) }));

// The screen also mounts the segments panel (M3-A4); here it only needs to see an empty list.
// Segment behaviour is tested in search-segments.test.tsx.
vi.mock("@/lib/api/sdk.gen", () => ({
  searchLeadsSearchLeadsPost: searchMock,
  searchAssignedLeadsSearchAssignedPost: assignedSearchMock,
  getAssignableUsersImportsAssignableUsersGet: assignableUsersMock,
  assignOwnerInBulkPeopleOwnerPost: assignOwnerMock,
  getFilterOptionsSearchFilterOptionsGet: optionsMock,
  listSegmentsSegmentsGet: listSegmentsMock,
  // The screen loads the import picker list on mount; an empty history is enough here.
  // A plain function, not vi.fn(): the suite resets mocks between tests.
  listImportsImportsGet: async () => ({ data: { items: [] }, response: { status: 200 } }),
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

/** The categories that have an option list live in the cascading "Filter by" menu (T-220). */
/**
 * Opens the named filter in the cascading menu (T-227: every filter is a row of it, including Job
 * title, Company name and Annual revenue); the second flyout then shows its control. Only one
 * second flyout is open at a time.
 */
async function openFilters(section?: RegExp) {
  const toggle = screen.getByRole("button", { name: "Filter by" });
  if (toggle.getAttribute("aria-expanded") !== "true") await userEvent.click(toggle);
  if (section) await userEvent.click(await screen.findByRole("menuitem", { name: section }));
}

beforeEach(() => {
  vi.resetAllMocks();
  auth.role = "rep";
  optionsMock.mockResolvedValue({ data: OPTIONS, response: { status: 200 } });
  listSegmentsMock.mockResolvedValue({ data: { items: [] }, response: { status: 200 } });
  assignableUsersMock.mockResolvedValue({
    data: [{ id: "rep-1", email: "rep@example.com" }],
    response: { status: 200 },
  });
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
    // Phase "Leads page" (T-207): Unassigned shows once, in the Owner column; the Status column no
    // longer repeats it, so a lead with no badges there has no stray text or dash.
    expect(within(screen.getByRole("table")).getAllByText("Unassigned", { exact: true })).toHaveLength(1);
  });

  it("shows the owner's name in the Owner column and only badges in the Status column", async () => {
    // An owned lead shows its owner once, in Owner; Status holds only the lead's state (T-207).
    searchMock.mockResolvedValue(
      answer([
        row("1", {
          owner: { id: "rep-1", name: "rep@example.com" },
          badges: ["replied"],
        }),
      ]),
    );
    render(<SearchScreen />);
    const table = await screen.findByRole("table");
    const rowElement = within(table).getAllByRole("row")[1];

    expect(within(rowElement).getAllByText("rep@example.com")).toHaveLength(1);
    expect(within(rowElement).queryByText(/Assigned to/)).not.toBeInTheDocument();
    expect(within(rowElement).getByText("Replied")).toBeInTheDocument();
  });

  it("renders a hostile name as plain text, not as HTML", async () => {
    searchMock.mockResolvedValue(answer([row("1", { first_name: "<img src=x onerror=alert(1)>" })]));
    const { container } = render(<SearchScreen />);
    expect(await screen.findByText(/<img src=x onerror=alert\(1\)>/)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("empty result: the shared empty state replaces the table, with the count and the disabled selection actions", async () => {
    // The shared DataTable shows its empty state instead of a header row and pager (T-207).
    searchMock.mockResolvedValue(answer([]));
    render(<SearchScreen />);

    expect(await screen.findByText("No leads yet")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByText("0 leads")).toBeInTheDocument();
    expect(screen.getByText("Import a lead file and the leads will show up here.")).toBeInTheDocument();
    // The Import link points at the real import page.
    expect(screen.getByRole("link", { name: "Import leads" })).toHaveAttribute("href", "/leads/import");
    // Nothing is ticked, so the toolbar shows only the count, no "0 selected" (T-212).
    expect(screen.getByRole("status")).toHaveTextContent("0 leads");
    expect(screen.getByRole("status")).not.toHaveTextContent("selected");
    expect(screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ })).toBeDisabled();
    expect(screen.queryByRole("navigation", { name: "Pagination" })).not.toBeInTheDocument();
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
    // The arrow is decoration (aria-hidden); the header's aria-sort says the direction. The exact
    // name "Company" does not match the "Company size" filter section.
    expect(screen.getByRole("columnheader", { name: "Company" })).toHaveAttribute("aria-sort", "ascending");
    await userEvent.click(screen.getByRole("button", { name: "Company" }));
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
    const pager = screen.getByRole("navigation", { name: "Pagination" });
    // Numbered footer: "Showing 1–100 of 120 leads", page 1 of 2 is the current numbered button.
    expect(within(pager).getByText(/Showing 1–100 of 120 leads/)).toBeInTheDocument();
    expect(within(pager).getByRole("button", { name: "Page 1" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({ body: expect.objectContaining({ offset: 100 }) }),
    );
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    await userEvent.click(await screen.findByRole("button", { name: "Previous" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({ body: expect.objectContaining({ offset: 0 }) }),
    );
  });

  it("the numbered buttons jump to the last page and back to page 1", async () => {
    searchMock.mockResolvedValue(answer([row("1")], 250));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    // 250 leads at 100 per page is 3 pages: 1, 2 and the last page, 3.
    await userEvent.click(screen.getByRole("button", { name: "Page 3" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({ body: expect.objectContaining({ offset: 200 }) }),
    );
    await userEvent.click(await screen.findByRole("button", { name: "Page 1" }));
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

    // Offered with nothing ticked. Order in the bar: Assign to (not shown to a rep), Select all,
    // then Export CSV.
    const selectAll = screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ });
    expect(selectAll).toBeEnabled();
    const exportCsv = screen.getByRole("button", { name: "Export CSV" });
    expect(selectAll.compareDocumentPosition(exportCsv) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const assignTo = screen.queryByRole("button", { name: "Assign to" });
    if (assignTo) {
      expect(assignTo.compareDocumentPosition(selectAll) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    // Nothing ticked yet: there is nothing to clear.
    expect(screen.queryByRole("button", { name: "Clear selection" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: "Select all leads on this page" }));
    expect(screen.getByRole("status")).toHaveTextContent("2 selected");
    // With a page ticked both buttons are offered: widen to every match, or clear (T-203).
    expect(screen.getByRole("button", { name: "Clear selection" })).toBeEnabled();
    expect(selectAll).toBeEnabled();
    await userEvent.click(selectAll);
    expect(screen.getByRole("status")).toHaveTextContent("120 selected");
    expect(screen.getByRole("checkbox", { name: "Select First1 Last" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add to campaign" })).toBeEnabled();

    await userEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(screen.getByRole("status")).not.toHaveTextContent("selected");
  });

  it("shows a self-scoped Assigned view with Done/Pending filtering for a Rep", async () => {
    // The Assigned endpoint supplies the owner's email and contact-history status.
    searchMock.mockResolvedValue(answer([row("global")]));
    const assignedRows = [
      row("done", { owner: { id: "rep-1", name: "rep@example.com" }, done: true }),
      row("pending", { owner: { id: "rep-1", name: "rep@example.com" }, done: false }),
    ];
    assignedSearchMock
      .mockResolvedValueOnce(answer(assignedRows, 2))
      .mockResolvedValueOnce(answer([assignedRows[0]], 1))
      .mockResolvedValueOnce(answer([assignedRows[1]], 1));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "Firstglobal Last" });

    await userEvent.click(screen.getByRole("button", { name: "Assigned" }));
    const table = await screen.findByRole("table");
    expect(await screen.findByRole("link", { name: "Firstdone Last" })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Firstpending Last" })).toBeInTheDocument();
    expect(within(table).getAllByText("rep@example.com")).toHaveLength(2);
    expect(within(table).getByText("Done")).toBeInTheDocument();
    expect(within(table).getByText("Pending")).toBeInTheDocument();
    expect(assignedSearchMock).toHaveBeenLastCalledWith({
      body: {
        filters: {},
        sort: "name",
        direction: "asc",
        limit: 100,
        offset: 0,
        status: "all",
      },
    });
    expect(screen.queryByRole("button", { name: "Export CSV" })).not.toBeInTheDocument();
    // In the Assigned view Select all only ever takes the rows on the page, never every match.
    await userEvent.click(screen.getByRole("button", { name: "Select all 2 leads" }));
    expect(screen.getByRole("status")).toHaveTextContent("2 selected");
    expect(screen.getByRole("status")).not.toHaveTextContent("every lead matching");
    expect(screen.getByRole("button", { name: "Select all 2 leads" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(screen.getByRole("status")).not.toHaveTextContent("selected");
    expect(screen.queryByRole("button", { name: "Assign to" })).not.toBeInTheDocument();
    expect(assignableUsersMock).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: /^Done$/ }));
    await waitFor(() =>
      expect(assignedSearchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ status: "done" }),
      }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("link", { name: "Firstpending Last" })).not.toBeInTheDocument(),
    );

    await userEvent.click(screen.getByRole("button", { name: /^Pending$/ }));
    await waitFor(() =>
      expect(assignedSearchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ status: "pending" }),
      }),
    );
    expect(await screen.findByRole("link", { name: "Firstpending Last" })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole("link", { name: "Firstdone Last" })).not.toBeInTheDocument(),
    );

    await userEvent.click(screen.getByRole("button", { name: "All leads" }));
    expect(await screen.findByRole("link", { name: "Firstglobal Last" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Filter assigned leads by status" })).not.toBeInTheDocument();
  });

  it("hides global rows while the Assigned request is loading", async () => {
    // A previous all-leads response is not shown while the narrower owner-scoped query loads.
    searchMock.mockResolvedValue(answer([row("outside")]));
    let resolveAssigned!: (value: ReturnType<typeof answer>) => void;
    assignedSearchMock.mockImplementation(
      () =>
        new Promise<ReturnType<typeof answer>>((resolve) => {
          resolveAssigned = resolve;
        }),
    );
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "Firstoutside Last" });

    await userEvent.click(screen.getByRole("button", { name: "Assigned" }));

    expect(screen.queryByRole("link", { name: "Firstoutside Last" })).not.toBeInTheDocument();
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    resolveAssigned(
      answer([
        row("mine", {
          owner: { id: "rep-1", name: "rep@example.com" },
          done: true,
        }),
      ]),
    );
    expect(await screen.findByRole("link", { name: "Firstmine Last" })).toBeInTheDocument();
  });

  it("shows an empty state when a Rep has no assigned leads", async () => {
    // A successful empty response is distinct from a failed request.
    searchMock.mockResolvedValue(answer([row("global")]));
    assignedSearchMock.mockResolvedValue(answer([]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "Firstglobal Last" });

    await userEvent.click(screen.getByRole("button", { name: "Assigned" }));

    // Nothing assigned and no filter applied: "nothing yet", not "no matches".
    const message = await screen.findByText("No assigned leads yet");
    expect(message).toBeInTheDocument();
    expect(screen.getByText("Leads assigned to you will show up here.")).toBeInTheDocument();
  });

  it("lets a manager assign selected leads to an active rep and refreshes the table", async () => {
    // Managers retain D-075 access and the result refresh shows the new owner status.
    auth.role = "manager";
    searchMock
      .mockResolvedValueOnce(
        answer([
          // Owned by a different rep, so assigning to rep-1 must ask before overwriting.
          row("1", { owner: { id: "rep-2", name: "other@example.com" } }),
          row("2", { owner: { id: "rep-1", name: "rep@example.com" } }),
        ], 2),
      )
      .mockResolvedValue(
        answer(
          [
            row("1", { owner: { id: "rep-1", name: "rep@example.com" } }),
            row("2", { owner: { id: "rep-1", name: "rep@example.com" } }),
          ],
          2,
        ),
      );
    assignOwnerMock.mockResolvedValue({
      data: { assigned: 1, unchanged: 1 },
      response: { status: 200 },
    });
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const assignButton = await screen.findByRole("button", { name: "Assign to" });
    await userEvent.click(screen.getByRole("checkbox", { name: "Select First1 Last" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Select First2 Last" }));
    await waitFor(() => expect(assignButton).toBeEnabled());
    await userEvent.click(assignButton);
    await userEvent.click(screen.getByRole("button", { name: "rep@example.com" }));

    // Lead 1 belongs to another rep, so the screen asks before overwriting (12-07 ownership check);
    // nothing is sent until the manager confirms.
    expect(await screen.findByText("Reassign leads owned by another rep?")).toBeInTheDocument();
    expect(assignOwnerMock).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Reassign anyway" }));
    await waitFor(() =>
      expect(assignOwnerMock).toHaveBeenCalledWith({
        body: { person_ids: ["1", "2"], owner_id: "rep-1", confirm_reassign: true },
      }),
    );
    expect(
      await screen.findByText("Assigned 1 lead to rep@example.com. 1 already assigned to rep@example.com."),
    ).toBeInTheDocument();
    // Both rows now show the new owner in the Owner column.
    await waitFor(() =>
      expect(within(screen.getByRole("table")).getAllByText("rep@example.com")).toHaveLength(2),
    );
    expect(
      assignButton.compareDocumentPosition(screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ })) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("keeps the selection and reports when the chosen rep was deactivated", async () => {
    // The backend rejects a rep who became inactive after the picker loaded.
    auth.role = "admin";
    searchMock.mockResolvedValue(answer([row("1")]));
    assignOwnerMock.mockResolvedValue(failure(422));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("checkbox", { name: "Select First1 Last" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Assign to" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Assign to" }));
    await userEvent.click(screen.getByRole("button", { name: "rep@example.com" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("That rep is no longer active");
    expect(screen.getByRole("status")).toHaveTextContent("1 selected");
  });

  it("reports an assignment request failure and keeps the selected leads", async () => {
    // A network rejection is visible to the user and does not clear a retryable selection.
    auth.role = "admin";
    searchMock.mockResolvedValue(answer([row("1")]));
    assignOwnerMock.mockRejectedValue(new Error("network unavailable"));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("checkbox", { name: "Select First1 Last" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Assign to" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Assign to" }));
    await userEvent.click(screen.getByRole("button", { name: "rep@example.com" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not assign the selected leads");
    expect(screen.getByRole("status")).toHaveTextContent("1 selected");
  });

  it("reports a network failure loading active reps", async () => {
    // A rejected picker request fails explicitly instead of leaving assignment stuck in loading.
    auth.role = "admin";
    assignableUsersMock.mockRejectedValue(new Error("network unavailable"));
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load active reps");
    expect(screen.getByRole("button", { name: "Assign to" })).toBeDisabled();
  });

  it("resolves select-all-matching to IDs before calling the existing bulk endpoint", async () => {
    // The existing endpoint accepts explicit IDs, so the selected filter is resolved first.
    auth.role = "admin";
    searchMock.mockResolvedValue(answer([row("1"), row("2")], 2));
    assignOwnerMock.mockResolvedValue({
      data: { assigned: 2, unchanged: 0 },
      response: { status: 200 },
    });
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Assign to" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Assign to" }));
    await userEvent.click(screen.getByRole("button", { name: "rep@example.com" }));

    await waitFor(() =>
      expect(assignOwnerMock).toHaveBeenCalledWith({
        body: { person_ids: ["1", "2"], owner_id: "rep-1" },
      }),
    );
  });

  it("does not partially assign select-all-matching when it exceeds the bulk limit", async () => {
    // More than the endpoint's 500-ID cap must fail before any assignment request.
    auth.role = "admin";
    searchMock.mockResolvedValue(answer([row("1")], 501));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await userEvent.click(screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Assign to" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Assign to" }));
    await userEvent.click(screen.getByRole("button", { name: "rep@example.com" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("supports up to 500 leads");
    expect(assignOwnerMock).not.toHaveBeenCalled();
  });

  it("disables assignment and explains when no active reps are available", async () => {
    // An empty active-rep response leaves the action disabled with a visible explanation.
    auth.role = "admin";
    assignableUsersMock.mockResolvedValue({ data: [], response: { status: 200 } });
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    expect(await screen.findByText("No active reps available")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Assign to" })).toBeDisabled();
  });

  it("does not render assignment controls for a rep", async () => {
    // Reps cannot initiate owner assignment from the page.
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    expect(screen.queryByRole("button", { name: "Assign to" })).not.toBeInTheDocument();
    expect(assignableUsersMock).not.toHaveBeenCalled();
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
    await userEvent.click(screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ }));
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
      expect(screen.queryByRole("button", { name: "Assigned" })).not.toBeInTheDocument();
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
    await waitFor(() => expect(bar).not.toHaveTextContent("selected"));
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

  it("several filter categories combine in one search; a category Clear unticks only that category", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Industry/);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Pharma" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Banking" }));
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    // Opening another category replaces the second flyout; the ticks stay in the draft.
    await userEvent.click(screen.getByRole("menuitem", { name: /^Company size/ }));
    await userEvent.click(await screen.findByRole("checkbox", { name: /^SMB/ }));

    await userEvent.click(screen.getByRole("menuitem", { name: /^Industry/ }));
    expect(await screen.findByRole("checkbox", { name: "Pharma" })).toBeChecked();
    // Clear on Industry leaves the Company size tick alone.
    await userEvent.click(screen.getByRole("button", { name: "Clear Industry selection" }));
    expect(screen.getByRole("checkbox", { name: "Pharma" })).not.toBeChecked();
    await userEvent.click(screen.getByRole("menuitem", { name: /^Company size/ }));
    expect(await screen.findByRole("checkbox", { name: /^SMB/ })).toBeChecked();

    await userEvent.click(screen.getByRole("menuitem", { name: /^Industry/ }));
    await userEvent.click(await screen.findByRole("checkbox", { name: "Pharma" }));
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

  it("Filter by opens a cascade: every filter is a row, categories with options show checkboxes", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const toggle = screen.getByRole("button", { name: "Filter by" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    // Nothing collapsible is left under Filter by (T-227): the three free-text/range filters are menu rows.
    for (const name of [/^Job title/, /^Company name/, /^Annual revenue/]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
    expect(screen.getByLabelText("Uses Salesforce")).toBeInTheDocument();
    for (const label of ["Eligible only", "Show opted-out"]) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }
    expect(screen.getByRole("button", { name: "Apply filters" })).toBeInTheDocument();

    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("menu", { name: "Filter by" });
    // Categories with options (the test data has industries and a size band), then the three that
    // open a text box or a range.
    expect(within(menu).getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Industry",
      "Company size",
      "Job title",
      "Company name",
      "Annual revenue",
    ]);
    expect(screen.queryByRole("checkbox", { name: "Pharma" })).not.toBeInTheDocument();

    await userEvent.click(within(menu).getByRole("menuitem", { name: "Industry" }));
    expect(await screen.findByRole("checkbox", { name: "Pharma" })).toBeInTheDocument();
    // Escape inside the second list closes it and keeps the first open. A click leaves focus on the
    // parent row (where Escape closes the whole menu), so focus the option first, as Tab/Arrow would.
    (await screen.findByRole("checkbox", { name: "Pharma" })).focus();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("checkbox", { name: "Pharma" })).not.toBeInTheDocument());
    expect(screen.getByRole("menu", { name: "Filter by" })).toBeInTheDocument();
    // A click outside closes the menu.
    await userEvent.click(document.body);
    await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  });

  it("job title terms and annual revenue are kept while folded and sent together on Apply", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    await userEvent.type(screen.getByRole("textbox", { name: /^Job title/ }), "CFO{Enter}");
    expect(screen.getByRole("button", { name: "Remove job title CFO" })).toBeInTheDocument();
    await openFilters(/^Annual revenue/);
    await userEvent.type(screen.getByLabelText("Minimum revenue"), "5");
    await userEvent.type(screen.getByLabelText("Maximum revenue"), "50");

    // Fold the whole group, then Apply: nothing typed is lost.
    await userEvent.click(screen.getByRole("button", { name: "Filter by" }));
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({
          filters: expect.objectContaining({ titles: ["CFO"], revenue_min: 5, revenue_max: 50 }),
        }),
      }),
    );
  });

  it("Enter adds a job title and a company name; the Add buttons are gone and the box keeps focus", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);

    expect(screen.queryByRole("button", { name: "Add job title" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add company name" })).not.toBeInTheDocument();

    const title = screen.getByRole("textbox", { name: /^Job title/ });
    await userEvent.type(title, "CFO{Enter}");
    expect(screen.getByRole("button", { name: "Remove job title CFO" })).toBeInTheDocument();
    expect(title).toHaveValue("");
    expect(title).toHaveFocus();

    await openFilters(/^Company name/);
    await userEvent.type(screen.getByRole("textbox", { name: /^Company name/ }), "Infosys{Enter}");
    expect(screen.getByRole("button", { name: "Remove company name Infosys" })).toBeInTheDocument();
  });

  it("Enter on an empty or whitespace-only term box adds nothing and does not apply filters", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    const callsBefore = searchMock.mock.calls.length;

    await userEvent.type(screen.getByRole("textbox", { name: /^Job title/ }), "{Enter}");
    await userEvent.type(screen.getByRole("textbox", { name: /^Job title/ }), "   {Enter}");

    expect(screen.queryByRole("button", { name: /^Remove job title/ })).not.toBeInTheDocument();
    expect(searchMock.mock.calls.length).toBe(callsBefore); // Enter must not trigger Apply filters
  });

  it("Enter while an IME composition is in progress does not add the term", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    const title = screen.getByRole("textbox", { name: /^Job title/ });
    fireEvent.change(title, { target: { value: "CFO" } });

    fireEvent.keyDown(title, { key: "Enter", isComposing: true });

    expect(screen.queryByRole("button", { name: /^Remove job title/ })).not.toBeInTheDocument();
  });

  it("the term boxes show example placeholders that do not mention Enter, plus a hidden hint", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    expect(screen.getByPlaceholderText("e.g. Sales Manager")).toBe(
      screen.getByRole("textbox", { name: /^Job title/ }),
    );
    await openFilters(/^Company name/);
    expect(screen.getByPlaceholderText("e.g. Infosys")).toBe(
      screen.getByRole("textbox", { name: /^Company name/ }),
    );
    for (const hint of screen.getAllByText("Press Enter to add.")) {
      expect(hint).toHaveClass("visually-hidden");
    }
  });

  it("only the active tab shows a count, taken from the search total", async () => {
    // T-260: no extra search calls; the other three tabs show no count.
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    expect(screen.getByRole("button", { name: "All" })).toHaveTextContent("All1");
    expect(screen.getByRole("button", { name: "Eligible" })).toHaveTextContent(/^Eligible$/);
    expect(screen.getByRole("button", { name: "Not eligible" })).toHaveTextContent(/^Not eligible$/);
    expect(screen.getByRole("button", { name: "Running campaign" })).toHaveTextContent(/^Running campaign$/);
  });

  it("no matches with a filter applied: 'No leads match your filters' with a Clear all button", async () => {
    searchMock.mockResolvedValueOnce(answer([row("1")])).mockResolvedValue(answer([]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    await userEvent.type(screen.getByRole("textbox", { name: /^Job title/ }), "CFO{Enter}");
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(await screen.findByText("No leads match your filters")).toBeInTheDocument();
    expect(screen.queryByText("No leads yet")).not.toBeInTheDocument();
    // "Clear all" also exists in the filter panel; this one is inside the empty state.
    const emptyState = screen.getByText("No leads match your filters").parentElement as HTMLElement;
    await userEvent.click(within(emptyState).getByRole("button", { name: "Clear all" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ filters: expect.not.objectContaining({ titles: ["CFO"] }) }),
      }),
    );
  });

  it("the Rows per page dropdown changes the page size and goes back to page 1", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    await userEvent.selectOptions(screen.getByLabelText("Rows per page"), "25");

    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ limit: 25, offset: 0 }),
      }),
    );
  });

  it("Escape clears the focused sentence box", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const box = screen.getByLabelText(/Describe who you are looking for/);

    await userEvent.type(box, "CFOs in Pune");
    await userEvent.keyboard("{Escape}");

    expect(box).toHaveValue("");
  });

  it("Status cell holds only the lead's state badges, with no 'Assigned to' text; the Owner column names the owner (T-263, T-207)", async () => {
    searchMock.mockResolvedValue(
      answer([row("1", { badges: ["replied"], owner: { id: "rep-1", name: "rep@example.com" } })]),
    );
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    expect(screen.queryByText(/Assigned to/)).not.toBeInTheDocument();
    const rowElement = within(screen.getByRole("table")).getAllByRole("row")[1];
    expect(within(rowElement).getByText("rep@example.com")).toBeInTheDocument();
    expect(within(rowElement).getByText("Replied")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "First1 Last" })).toHaveAttribute("href", "/leads/1");
  });

  it("Uses Salesforce sits in its own Prospects card, apart from the foldable Filters card", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const filters = screen.getByRole("region", { name: "Filter options" });
    const prospects = screen.getByRole("region", { name: "Prospect filters" });
    expect(within(prospects).getByText("Uses Salesforce")).toBeInTheDocument();
    expect(screen.queryByText(/Prospects Uses Salesforce/)).not.toBeInTheDocument();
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
    await userEvent.click(screen.getByRole("button", { name: "Filter by" }));
    await userEvent.selectOptions(within(prospects).getByLabelText("Uses Salesforce"), "true");
    await userEvent.click(apply);
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ filters: expect.objectContaining({ uses_salesforce: true }) }),
      }),
    );
  });

  describe("slim toolbar row (T-212)", () => {
    it("shows the count and the actions in one row, with no selection box or helper line", async () => {
      auth.role = "manager";
      searchMock.mockResolvedValue(answer([row("1"), row("2")], 5868));
      render(<SearchScreen />);
      await screen.findByRole("link", { name: "First1 Last" });

      expect(screen.getByRole("status")).toHaveTextContent("5,868 leads");
      expect(screen.getByRole("status")).not.toHaveTextContent("selected");
      expect(screen.queryByText(/Tick one or more leads/)).not.toBeInTheDocument();
      // The table no longer repeats the count; the toolbar owns it.
      expect(screen.getAllByText(/^5,868 leads/)).toHaveLength(1);
      const selectAll = screen.getByRole("button", { name: "Select all 5,868 leads" });
      expect(selectAll.parentElement).toContainElement(screen.getByRole("button", { name: "Assign to" }));

      await userEvent.click(screen.getByRole("checkbox", { name: "Select First1 Last" }));
      expect(screen.getByRole("status")).toHaveTextContent("5,868 leads · 1 selected");
      expect(screen.getByRole("button", { name: "Clear selection" })).toBeInTheDocument();
    });

    it("explains a disabled Assign to in a tooltip that opens from the keyboard, then goes away once a lead is ticked", async () => {
      auth.role = "manager";
      searchMock.mockResolvedValue(answer([row("1")]));
      render(<SearchScreen />);
      await screen.findByRole("link", { name: "First1 Last" });

      const assign = await screen.findByRole("button", { name: "Assign to" });
      expect(assign).toBeDisabled();
      const host = assign.parentElement as HTMLElement;
      act(() => host.focus());
      expect(await screen.findByRole("tooltip")).toHaveTextContent("Tick one or more leads to assign them to a rep");
      await userEvent.keyboard("{Escape}"); // Escape dismisses it, as for every shared tooltip
      expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole("checkbox", { name: "Select First1 Last" }));
      await waitFor(() => expect(assign).toBeEnabled());
      expect(host).not.toHaveAttribute("tabindex");
    });

    it("explains the green and amber rows in an info-icon tooltip, not in a line of text", async () => {
      searchMock.mockResolvedValue(
        answer([
          row("1", { in_cooling_period: true }),
          row("2", { active_campaign_name: "Q1 push" }),
        ]),
      );
      render(<SearchScreen />);
      await screen.findByRole("link", { name: "First1 Last" });

      expect(screen.queryByText(/Amber rows are cooling off/)).not.toBeInTheDocument();
      const info = screen.getByRole("button", { name: "What do the row colours mean?" });
      act(() => info.focus());
      const tip = await screen.findByRole("tooltip");
      expect(tip).toHaveTextContent("Green rows are in a running campaign.");
      expect(tip).toHaveTextContent("Amber rows are cooling off");
    });

    it("has no info icon when no row is tinted", async () => {
      searchMock.mockResolvedValue(answer([row("1")]));
      render(<SearchScreen />);
      await screen.findByRole("link", { name: "First1 Last" });

      expect(screen.queryByRole("button", { name: "What do the row colours mean?" })).not.toBeInTheDocument();
    });
  });

  it("every row has an eye icon link to the lead page, and the footer has numbered pages", async () => {
    searchMock.mockResolvedValue(answer([row("1")], 120));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    const eye = screen.getByRole("link", { name: "View lead First1 Last" });
    expect(eye).toHaveAttribute("href", screen.getByRole("link", { name: "First1 Last" }).getAttribute("href"));
    expect(screen.getByRole("columnheader", { name: "Action" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Page 2" })).toBeInTheDocument();
  });

  it("the sentence box has no Search button and no visible hint", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    expect(screen.getByPlaceholderText("CFOs at pharma companies in Karnataka")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Search" })).not.toBeInTheDocument();
    expect(screen.queryByText(/press Search or Enter/i)).not.toBeInTheDocument();
    // The sentence box is no longer inside the Filters panel.
    const filters = screen.getByRole("region", { name: "Filters" });
    expect(within(filters).queryByPlaceholderText("CFOs at pharma companies in Karnataka")).not.toBeInTheDocument();
  });

  it("Apply filters and Clear all are the two footer buttons of the filter card", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    expect(screen.getByRole("button", { name: "Apply filters" })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Clear all" }).length).toBeGreaterThan(0);
  });

  it("the left column is one outer card with four panels in order: uploaded file, sentence, filters, saved segments", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    const sidebar = screen.getByRole("complementary", { name: "Search and filters" });
    const names = within(sidebar)
      .getAllByRole("region")
      .map((region) => region.getAttribute("aria-label"))
      .filter((name) => ["Uploaded file filter", "Search by sentence", "Filters", "Saved segments"].includes(name ?? ""));
    expect(names).toEqual(["Uploaded file filter", "Search by sentence", "Filters", "Saved segments"]);
    expect(
      within(screen.getByRole("region", { name: "Search by sentence" })).getByPlaceholderText(
        "CFOs at pharma companies in Karnataka",
      ),
    ).toBeInTheDocument();
  });
});
