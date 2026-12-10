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
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
    expect(within(screen.getByRole("table")).getAllByText("Unassigned", { exact: true })).toHaveLength(2);
  });

  it("shows assigned-to status text and keeps badges in the Status column", async () => {
    // An owned lead keeps its owner label and engagement badges alongside the new status text.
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

    expect(within(rowElement).getByText("rep@example.com")).toBeInTheDocument();
    expect(within(rowElement).getByText("Assigned to rep@example.com")).toBeInTheDocument();
    expect(within(rowElement).getByText("Replied")).toBeInTheDocument();
  });

  it("renders a hostile name as plain text, not as HTML", async () => {
    searchMock.mockResolvedValue(answer([row("1", { first_name: "<img src=x onerror=alert(1)>" })]));
    const { container } = render(<SearchScreen />);
    expect(await screen.findByText(/<img src=x onerror=alert\(1\)>/)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });

  it("empty result: the message sits inside the table under the headers, with toolbar and pager", async () => {
    // Same card as a populated result: header row, disabled toolbar actions and a 0–0 pager (T-270).
    searchMock.mockResolvedValue(answer([]));
    render(<SearchScreen />);

    const message = await screen.findByText("No leads yet");
    const table = screen.getByRole("table");
    expect(table).toContainElement(message);
    expect(message.closest("td")).toHaveAttribute("colspan", "9");
    for (const name of ["Name", "Title", "Company", "Location", "Email", "Owner", "Last contacted", "Status"]) {
      expect(within(table).getByRole("columnheader", { name: new RegExp(name) })).toBeInTheDocument();
    }
    expect(screen.getByText("Import a lead file and the leads will show up here.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Import leads" })).toHaveAttribute("href", "/import");
    expect(screen.getByText("0 selected")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ })).toBeDisabled();
    expect(screen.getByText(/0–0 of 0 leads/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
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
    const selectAll = screen.getByRole("button", { name: /^Select all( [\d,]+ leads)?$/ });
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
    expect(screen.queryByRole("button", { name: /^Select all( [\d,]+ leads)?$/ })).not.toBeInTheDocument();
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

    const message = await screen.findByText("No assigned leads match these filters.");
    expect(screen.getByRole("table")).toContainElement(message);
  });

  it("lets a manager assign selected leads to an active rep and refreshes the table", async () => {
    // Managers retain D-075 access and the result refresh shows the new owner status.
    auth.role = "manager";
    searchMock
      .mockResolvedValueOnce(
        answer([
          row("1", { owner: { id: "old-rep", name: "old@example.com" } }),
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

    expect(assignOwnerMock).toHaveBeenCalledWith({
      body: { person_ids: ["1", "2"], owner_id: "rep-1" },
    });
    expect(
      await screen.findByText("Assigned 1 lead to rep@example.com. 1 already assigned to rep@example.com."),
    ).toBeInTheDocument();
    expect(await screen.findAllByText("Assigned to rep@example.com")).toHaveLength(2);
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
    await userEvent.type(screen.getByRole("textbox", { name: /^Job title/ }), "CFO{Enter}");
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

  it("Enter adds a job title and a company name; the Add buttons are gone and the box keeps focus", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    await openFilters(/^Company name/);

    expect(screen.queryByRole("button", { name: "Add job title" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add company name" })).not.toBeInTheDocument();

    const title = screen.getByRole("textbox", { name: /^Job title/ });
    await userEvent.type(title, "CFO{Enter}");
    expect(screen.getByRole("button", { name: "Remove job title CFO" })).toBeInTheDocument();
    expect(title).toHaveValue("");
    expect(title).toHaveFocus();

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
    await openFilters(/^Company name/);

    expect(screen.getByPlaceholderText("e.g. Sales Manager")).toBe(
      screen.getByRole("textbox", { name: /^Job title/ }),
    );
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
    expect(screen.getByRole("button", { name: "Not Eligible" })).toHaveTextContent(/^Not Eligible$/);
    expect(screen.getByRole("button", { name: "Running Campaign" })).toHaveTextContent(/^Running Campaign$/);
  });

  it("no matches with a filter applied: 'No leads match your filters' with a Clear filters button", async () => {
    searchMock.mockResolvedValueOnce(answer([row("1")])).mockResolvedValue(answer([]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });
    await openFilters(/^Job title/);
    await userEvent.type(screen.getByRole("textbox", { name: /^Job title/ }), "CFO{Enter}");
    await userEvent.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(await screen.findByText("No leads match your filters")).toBeInTheDocument();
    expect(screen.queryByText("No leads yet")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() =>
      expect(searchMock).toHaveBeenLastCalledWith({
        body: expect.objectContaining({ filters: expect.not.objectContaining({ titles: ["CFO"] }) }),
      }),
    );
  });

  it("the Per page dropdown changes the page size and goes back to page 1", async () => {
    searchMock.mockResolvedValue(answer([row("1")]));
    render(<SearchScreen />);
    await screen.findByRole("link", { name: "First1 Last" });

    await userEvent.selectOptions(screen.getByLabelText("Per page"), "25");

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
