/**
 * Component tests for the company page (task M3-B5).
 *
 * Needed so the company facts, the general channels, the people table with links to lead pages,
 * paging and the display of the server's refusals cannot regress unnoticed. The generated API
 * client is faked, so no request is sent, and every record below is synthetic.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CompanyPage from "@/components/lead/CompanyPage";

const mocks = vi.hoisted(() => ({ company: vi.fn(), people: vi.fn() }));

vi.mock("@/lib/api-client", () => ({
  getCompanyCompaniesCompanyIdGet: mocks.company,
  listCompanyPeopleCompaniesCompanyIdPeopleGet: mocks.people,
}));

const company = {
  id: "c1",
  name: "Acme Rockets",
  domain: "acme.example",
  name_is_derived: false,
  industry: "Manufacturing",
  naics: "33",
  sic: null,
  employee_count: 120,
  annual_revenue: "5000000.00",
  funding_stage: "Series B",
  latest_funding_round_type: null,
  total_funding: null,
  latest_funding_date: null,
  technologies: ["salesforce", "aws"],
  keywords: [],
  uses_salesforce: true,
  hq_city: "Pune",
  hq_state: null,
  hq_country: "India",
  founded_year: 1999,
  channels: [{ channel_type: "email", value: "info@acme.example" }],
  people_total: 1,
};
const person = {
  id: "p1",
  first_name: "Jane",
  last_name: "Doe",
  title: "CTO",
  owner_email: null,
  last_contacted_at: "2026-11-20T09:00:00Z",
  replied_at: null,
};

function ok(data: unknown) {
  return { data, response: { status: 200 } };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.company.mockResolvedValue(ok(company));
  mocks.people.mockResolvedValue(ok({ items: [person], total: 1, limit: 25, offset: 0 }));
});

describe("CompanyPage", () => {
  it("shows the facts, the general channels and the people with links to their lead pages", async () => {
    render(<CompanyPage companyId="c1" />);

    expect(await screen.findByRole("heading", { name: "Acme Rockets" })).toBeInTheDocument();
    expect(screen.getByText("Manufacturing")).toBeInTheDocument();
    expect(screen.getByText("Pune, India")).toBeInTheDocument();
    expect(screen.getByText("salesforce, aws")).toBeInTheDocument();
    expect(screen.getByText("email: info@acme.example")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "People (1)" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Jane Doe" })).toHaveAttribute("href", "/leads/p1");
    expect(screen.getByText("Unassigned")).toBeInTheDocument();
    expect(mocks.people).toHaveBeenCalledWith({
      path: { company_id: "c1" },
      query: { limit: 25, offset: 0 },
    });
  });

  it("says when the company has no people", async () => {
    mocks.people.mockResolvedValue(ok({ items: [], total: 0, limit: 25, offset: 0 }));
    render(<CompanyPage companyId="c1" />);

    expect(await screen.findByText("No people at this company yet.")).toBeInTheDocument();
  });

  it("the Next button asks the server for the following page", async () => {
    mocks.people.mockResolvedValue(ok({ items: [person], total: 40, limit: 25, offset: 0 }));
    const user = userEvent.setup();
    render(<CompanyPage companyId="c1" />);

    await user.click(await screen.findByRole("button", { name: "Next" }));

    await waitFor(() =>
      expect(mocks.people).toHaveBeenLastCalledWith({
        path: { company_id: "c1" },
        query: { limit: 25, offset: 25 },
      }),
    );
  });

  it("an unknown company shows the server's message", async () => {
    mocks.company.mockResolvedValue({ error: {}, response: { status: 404 } });
    mocks.people.mockResolvedValue({ error: {}, response: { status: 404 } });
    render(<CompanyPage companyId="c1" />);

    expect((await screen.findByRole("alert")).textContent).toContain("no longer exists");
  });
});
