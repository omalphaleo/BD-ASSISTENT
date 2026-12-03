/**
 * Tests for the admin-only assigned-lead panel on an import progress page.
 *
 * Needed so SQL-backed rep summaries, inactive labels, status filtering and empty imports remain
 * visible and functional. The generated API call is mocked with synthetic server responses.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AssignedLeadsPanel from "@/components/import/AssignedLeadsPanel";

const mocks = vi.hoisted(() => ({ assigned: vi.fn() }));

vi.mock("@/lib/api-client", () => ({}));
vi.mock("@/lib/api/sdk.gen", () => ({
  ...globalThis.createEmptyImportHistorySdkMock(),
  getAssignedLeadsImportsImportIdAssignedLeadsGet: mocks.assigned,
}));

const REP_A = {
  id: "rep-a",
  email: "a@example.com",
  is_active: true,
  assigned: 2,
  done: 1,
  pending: 1,
};
const REP_B = {
  id: "rep-b",
  email: "b@example.com",
  is_active: false,
  assigned: 1,
  done: 0,
  pending: 1,
};

beforeEach(() => {
  vi.resetAllMocks();
});

describe("AssignedLeadsPanel", () => {
  it("shows reps and counts, then requests the selected Done filter", async () => {
    const user = userEvent.setup();
    mocks.assigned
      .mockResolvedValueOnce({
        data: { reps: [REP_A, REP_B], items: [], total: 0, limit: 25, offset: 0 },
        response: { status: 200 },
      })
      .mockResolvedValueOnce({
        data: {
          reps: [REP_A, REP_B],
          items: [
            {
              id: "lead-1",
              first_name: "Ada",
              last_name: "Lovelace",
              email: "ada@example.com",
              company_name: "Analytical Engines",
              title: null,
              done: true,
            },
            {
              id: "lead-2",
              first_name: "Grace",
              last_name: "Hopper",
              email: null,
              company_name: null,
              title: null,
              done: false,
            },
          ],
          total: 2,
          limit: 25,
          offset: 0,
        },
        response: { status: 200 },
      })
      .mockResolvedValueOnce({
        data: {
          reps: [REP_A, REP_B],
          items: [
            {
              id: "lead-1",
              first_name: "Ada",
              last_name: "Lovelace",
              email: "ada@example.com",
              company_name: "Analytical Engines",
              title: null,
              done: true,
            },
          ],
          total: 1,
          limit: 25,
          offset: 0,
        },
        response: { status: 200 },
      });

    render(<AssignedLeadsPanel importId="import-1" />);

    expect(await screen.findByRole("button", { name: "View leads for a@example.com" })).toBeInTheDocument();
    expect(screen.queryByText("Analytical Engines")).not.toBeInTheDocument();
    expect(screen.getByText("Inactive")).toBeInTheDocument();
    expect(
      within(screen.getByRole("row", { name: /a@example.com/ }))
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["2", "1", "1"]);
    expect(
      within(screen.getByRole("row", { name: /b@example.com/ }))
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    ).toEqual(["1", "0", "1"]);

    await user.click(screen.getByRole("button", { name: "View leads for a@example.com" }));
    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getByText("Grace Hopper")).toBeInTheDocument();
    await user.click(
      within(screen.getByRole("group", { name: "Filter assigned leads" })).getByRole("button", {
        name: "Done",
      }),
    );

    await waitFor(() => {
      expect(mocks.assigned).toHaveBeenCalledTimes(3);
      expect(mocks.assigned.mock.calls[2][0].query).toEqual({
        owner_id: "rep-a",
        status: "done",
        limit: 25,
        offset: 0,
      });
    });
    expect(await screen.findByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.queryByText("Grace Hopper")).not.toBeInTheDocument();
  });

  it("shows the empty state when this import has no assigned leads", async () => {
    mocks.assigned.mockResolvedValue({
      data: { reps: [], items: [], total: 0, limit: 25, offset: 0 },
      response: { status: 200 },
    });

    render(<AssignedLeadsPanel importId="import-empty" />);

    expect(
      await screen.findByText("No leads from this import are currently assigned."),
    ).toBeInTheDocument();
  });
});
